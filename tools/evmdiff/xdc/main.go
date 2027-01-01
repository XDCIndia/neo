// A worker for evmdiff: reads one state test on each line of the standard input, runs it with the EVM
// of XDPoSChain, and writes one line with what happened. No node, no disk.
package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"math/big"
	"os"
	"strings"

	"github.com/XinFinOrg/XDPoSChain/common"
	"github.com/XinFinOrg/XDPoSChain/core"
	"github.com/XinFinOrg/XDPoSChain/core/rawdb"
	"github.com/XinFinOrg/XDPoSChain/core/state"
	"github.com/XinFinOrg/XDPoSChain/core/types"
	"github.com/XinFinOrg/XDPoSChain/core/vm"
	"github.com/XinFinOrg/XDPoSChain/crypto"
	"github.com/XinFinOrg/XDPoSChain/params"
	"github.com/XinFinOrg/XDPoSChain/rlp"
	"github.com/holiman/uint256"
)

type result struct {
	Name   string `json:"name"`
	Root   string `json:"root"`
	Logs   string `json:"logs"`
	Gas    uint64 `json:"gas"`
	Status string `json:"status"` // ok, revert, fail, refused or crash
	Output string `json:"output"` // hash of the return data
	Error  string `json:"error"`  // for people: the words differ between clients
}

type test struct {
	Env struct {
		Coinbase  common.Address `json:"currentCoinbase"`
		GasLimit  string         `json:"currentGasLimit"`
		Number    string         `json:"currentNumber"`
		Timestamp string         `json:"currentTimestamp"`
		BaseFee   string         `json:"currentBaseFee"`
	} `json:"env"`
	Pre map[common.Address]struct {
		Balance, Nonce, Code string
		Storage              map[string]string
	} `json:"pre"`
	Tx struct {
		Data, GasLimit, Value                                           []string
		Nonce, To, GasPrice, MaxFeePerGas, MaxPriorityFeePerGas, Sender string
		AccessLists                                                     []types.AccessList
		AuthorizationList                                               []struct{ ChainID, Address, Nonce, V, R, S string }
	} `json:"transaction"`
	Post map[string]json.RawMessage `json:"post"`
}

func num(s string) *big.Int {
	n, ok := new(big.Int).SetString(strings.TrimPrefix(s, "0x"), 16)
	if !ok {
		panic("not a hex number: " + s)
	}
	return n
}

func main() {
	in := bufio.NewReaderSize(os.Stdin, 1<<20)
	out := json.NewEncoder(os.Stdout)
	for {
		line, err := in.ReadBytes('\n')
		if len(line) > 1 {
			tests := map[string]*test{}
			if e := json.Unmarshal(line, &tests); e != nil {
				fmt.Fprintln(os.Stderr, "bad input:", e)
				os.Exit(2)
			}
			for name, t := range tests {
				for fork := range t.Post {
					if e := out.Encode(safely(name, fork, t)); e != nil {
						os.Exit(0) // evmdiff has gone
					}
				}
			}
		}
		if err != nil {
			return
		}
	}
}

// safely turns a panic of the EVM into a result: it is a finding, and the other tests go on.
func safely(name, fork string, t *test) (r result) {
	defer func() {
		if p := recover(); p != nil {
			r = result{Name: name, Status: "crash", Error: fmt.Sprint(p)}
		}
	}()
	return run(name, fork, t)
}

// XDPoSChain's own table of test forks ends at Byzantium. These are its later forks from block 0, without
// the rules that only XDC has (TRC21 fees, burnt fees), so the results can be compared with Ethereum.
var forks = map[string]*params.ChainConfig{"Cancun": upTo(0), "Prague": upTo(1), "Osaka": upTo(2)}

func upTo(n int) *params.ChainConfig {
	z := new(big.Int)
	c := &params.ChainConfig{ChainID: big.NewInt(1), HomesteadBlock: z, EIP150Block: z, EIP155Block: z, EIP158Block: z, ByzantiumBlock: z, ConstantinopleBlock: z,
		PetersburgBlock: z, IstanbulBlock: z, BerlinBlock: z, LondonBlock: z, MergeBlock: z, ShanghaiBlock: z,
		TIPXDCXCancellationFeeBlock: z, // without it STATICCALL may write
		EIP1559Block:                z, CancunBlock: z}
	if n > 0 {
		c.PragueBlock = z
	}
	if n > 1 {
		c.OsakaBlock = z
	}
	return c
}

func run(name, fork string, t *test) result {
	config, ok := forks[fork]
	if !ok {
		panic("this worker has no fork " + fork)
	}
	env, tx := t.Env, t.Tx
	number, baseFee := num(env.Number), num(env.BaseFee)
	sdb := state.NewDatabase(rawdb.NewMemoryDatabase())
	st, err := state.New(types.EmptyRootHash, sdb)
	if err != nil {
		panic(err)
	}
	for addr, a := range t.Pre {
		st.SetCode(addr, common.FromHex(a.Code))
		st.SetNonce(addr, num(a.Nonce).Uint64(), 0)
		st.SetBalance(addr, num(a.Balance), 0)
		for k, v := range a.Storage {
			st.SetState(addr, common.BigToHash(num(k)), common.BigToHash(num(v)))
		}
	}
	pre, err := st.Commit(0, false)
	if err != nil {
		panic(err)
	}
	if st, err = state.New(pre, sdb); err != nil {
		panic(err)
	}

	msg := &core.Message{From: common.HexToAddress(tx.Sender), Nonce: num(tx.Nonce).Uint64(), Value: (num(tx.Value[0])),
		GasLimit: num(tx.GasLimit[0]).Uint64(), Data: common.FromHex(tx.Data[0])}
	if tx.To != "" {
		to := common.HexToAddress(tx.To)
		msg.To = &to
	}
	feeCap, tip := tx.MaxFeePerGas, tx.MaxPriorityFeePerGas
	if feeCap == "" {
		feeCap, tip = tx.GasPrice, tx.GasPrice
	}
	price := new(big.Int).Add(num(tip), baseFee)
	if price.Cmp(num(feeCap)) > 0 {
		price = num(feeCap)
	}
	msg.GasFeeCap, msg.GasTipCap, msg.GasPrice = (num(feeCap)), (num(tip)), (price)
	if len(tx.AccessLists) > 0 {
		msg.AccessList = tx.AccessLists[0]
	}
	for _, a := range tx.AuthorizationList {
		msg.SetCodeAuthorizations = append(msg.SetCodeAuthorizations, types.SetCodeAuthorization{ChainID: *uint256.MustFromBig(num(a.ChainID)),
			Address: common.HexToAddress(a.Address), Nonce: num(a.Nonce).Uint64(), V: uint8(num(a.V).Uint64()), R: *uint256.MustFromBig(num(a.R)), S: *uint256.MustFromBig(num(a.S))})
	}

	random := common.Hash{}
	context := vm.BlockContext{CanTransfer: core.CanTransfer, Transfer: core.Transfer, Coinbase: env.Coinbase, BlockNumber: number,
		GetHash: func(n uint64) common.Hash {
			return common.BytesToHash(crypto.Keccak256([]byte(new(big.Int).SetUint64(n).String())))
		},
		Time: num(env.Timestamp).Uint64(), Difficulty: new(big.Int), GasLimit: num(env.GasLimit).Uint64(), BaseFee: baseFee, Random: &random}
	evm := vm.NewEVM(context, st, nil, config, vm.Config{})
	before := st.Snapshot()
	got, err := core.ApplyMessage(evm, msg, core.NewGasPool(context.GasLimit), env.Coinbase)
	res := result{Name: name, Status: "ok"}
	if err != nil {
		st.RevertToSnapshot(before)
		res.Status, res.Error = "refused", err.Error()
	} else {
		res.Gas, res.Output = got.UsedGas, crypto.Keccak256Hash(got.ReturnData).Hex()
		if got.Err != nil {
			res.Status, res.Error = "fail", got.Err.Error()
			if got.Err == vm.ErrExecutionReverted {
				res.Status = "revert"
			}
		}
		// as the official state tests do: the coinbase is touched, also without a fee
		st.AddBalance(env.Coinbase, new(big.Int), 0)
	}
	logs, err := rlp.EncodeToBytes(st.Logs())
	if err != nil {
		panic(err)
	}
	res.Logs = crypto.Keccak256Hash(logs).Hex()
	root, err := st.Commit(number.Uint64(), true)
	if err != nil {
		panic(err)
	}
	res.Root = root.Hex()
	return res
}
