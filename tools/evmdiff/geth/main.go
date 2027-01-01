// A worker for evmdiff: reads one state test on each line of the standard input, runs it with the EVM
// of go-ethereum, and writes one line with what happened. No node, no disk.
package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"math/big"
	"os"
	"strings"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/core"
	"github.com/ethereum/go-ethereum/core/rawdb"
	"github.com/ethereum/go-ethereum/core/state"
	"github.com/ethereum/go-ethereum/core/types"
	"github.com/ethereum/go-ethereum/core/vm"
	"github.com/ethereum/go-ethereum/crypto"
	"github.com/ethereum/go-ethereum/params"
	"github.com/ethereum/go-ethereum/rlp"
	"github.com/ethereum/go-ethereum/tests"
	"github.com/ethereum/go-ethereum/triedb"
	"github.com/ethereum/go-ethereum/triedb/hashdb"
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

var forks = map[string]*params.ChainConfig{}

func init() {
	for _, f := range []string{"Cancun", "Prague", "Osaka"} {
		forks[f] = tests.Forks[f]
	}
}

func run(name, fork string, t *test) result {
	config, ok := forks[fork]
	if !ok {
		panic("this worker has no fork " + fork)
	}
	env, tx := t.Env, t.Tx
	number, baseFee := num(env.Number), num(env.BaseFee)
	rules := config.Rules(number, true, num(env.Timestamp).Uint64())
	tdb := triedb.NewDatabase(rawdb.NewMemoryDatabase(), &triedb.Config{HashDB: hashdb.Defaults})
	defer tdb.Close()
	sdb := state.NewDatabase(tdb, nil)
	st, err := state.New(types.EmptyRootHash, sdb)
	if err != nil {
		panic(err)
	}
	for addr, a := range t.Pre {
		st.SetCode(addr, common.FromHex(a.Code), 0)
		st.SetNonce(addr, num(a.Nonce).Uint64(), 0)
		st.SetBalance(addr, uint256.MustFromBig(num(a.Balance)), 0)
		for k, v := range a.Storage {
			st.SetState(addr, common.BigToHash(num(k)), common.BigToHash(num(v)))
		}
	}
	pre, err := st.Commit(params.Rules{}, 0)
	if err != nil {
		panic(err)
	}
	if st, err = state.New(pre, sdb); err != nil {
		panic(err)
	}

	msg := &core.Message{From: common.HexToAddress(tx.Sender), Nonce: num(tx.Nonce).Uint64(), Value: uint256.MustFromBig(num(tx.Value[0])),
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
	msg.GasFeeCap, msg.GasTipCap, msg.GasPrice = uint256.MustFromBig(num(feeCap)), uint256.MustFromBig(num(tip)), uint256.MustFromBig(price)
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
		Time: num(env.Timestamp).Uint64(), Difficulty: new(big.Int), GasLimit: num(env.GasLimit).Uint64(), BaseFee: baseFee, BlobBaseFee: big.NewInt(1), Random: &random}
	evm := vm.NewEVM(context, st, config, vm.Config{})
	before := st.Snapshot()
	got, err := core.ApplyMessage(evm, msg, core.NewGasPool(context.GasLimit))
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
		st.AddBalance(env.Coinbase, new(uint256.Int), 0)
	}
	logs, err := rlp.EncodeToBytes(st.Logs())
	if err != nil {
		panic(err)
	}
	res.Logs = crypto.Keccak256Hash(logs).Hex()
	root, err := st.Commit(rules, number.Uint64())
	if err != nil {
		panic(err)
	}
	res.Root = root.Hex()
	return res
}
