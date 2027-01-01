package main

import (
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math/big"
	"sort"
)

// A Snip is a piece of code that can be removed without breaking the rest: shrinking works on snips.
type Snip struct {
	Kind string
	Code []byte
	Refs []int // places in Code that hold a 2-byte jump target, counted from the start of the snip
}

// A Program is its snips and then an ending that shows memory and stack to the outside.
type Program []Snip

func (p Program) Bytes() []byte {
	var out []byte
	for _, s := range p {
		base := len(out)
		out = append(out, s.Code...)
		for _, r := range s.Refs {
			to := int(out[base+r])<<8 + int(out[base+r+1]) + base
			out[base+r], out[base+r+1] = byte(to>>8), byte(to)
		}
	}
	return out
}

type Account struct {
	Addr    string
	Balance *big.Int
	Nonce   uint64
	Storage map[uint64]uint64
	Code    Program
	Raw     []byte // code that is no program, such as a delegation
}

type Access struct {
	Address string   `json:"address"`
	Keys    []string `json:"storageKeys"`
}

type Auth struct {
	ChainID string `json:"chainId"`
	Address string `json:"address"`
	Nonce   string `json:"nonce"`
	V       string `json:"v"`
	R       string `json:"r"`
	S       string `json:"s"`
	Signer  string `json:"signer"`
}

type Case struct {
	ID       int
	Fork     string
	BaseFee  uint64
	Accounts []Account
	To       string  // empty: the transaction creates a contract
	Init     Program // its code then
	Data     []byte
	Value    uint64
	Gas      uint64
	Nonce    uint64
	GasPrice uint64 // legacy and access-list transactions
	MaxFee   uint64 // the others
	Tip      uint64
	Dynamic  bool
	Access   []Access
	Auths    []Auth
}

//go:embed seeds.json
var seedFile []byte

var seeds struct {
	Sender, Key string
	Signers     []string
	Contracts   []string
	Auths       []Auth
	Precompiles map[string][]string
}

func init() {
	if err := json.Unmarshal(seedFile, &seeds); err != nil {
		panic(err)
	}
}

func hx(n uint64) string { return fmt.Sprintf("0x%x", n) }

const zero32 = "0x0000000000000000000000000000000000000000000000000000000000000000"

// StateTest is the case in the format of the official state tests. `want` is what a right EVM must end
// with; without it the file is good for a worker only.
func (c *Case) StateTest(want Result) map[string]any {
	post := map[string]any{"hash": want.Root, "logs": want.Logs, "indexes": map[string]int{"data": 0, "gas": 0, "value": 0}}
	if want.Root == "" {
		post["hash"], post["logs"] = zero32, zero32
	}
	if want.Status == "refused" { // runners take a refusal as a failure unless the file expects it
		post["expectException"] = "TransactionException"
	}
	pre := map[string]any{}
	for _, a := range c.Accounts {
		st := map[string]string{}
		for k, v := range a.Storage {
			if v != 0 {
				st[hx(k)] = hx(v)
			}
		}
		code := a.Raw
		if code == nil {
			code = a.Code.Bytes()
		}
		pre[a.Addr] = map[string]any{"balance": "0x" + a.Balance.Text(16), "nonce": hx(a.Nonce), "code": "0x" + hex.EncodeToString(code), "storage": st}
	}
	data := c.Data
	if c.To == "" {
		data = c.Init.Bytes()
	}
	tx := map[string]any{"data": []string{"0x" + hex.EncodeToString(data)}, "gasLimit": []string{hx(c.Gas)}, "value": []string{hx(c.Value)},
		"nonce": hx(c.Nonce), "to": c.To, "secretKey": seeds.Key, "sender": seeds.Sender}
	if c.Dynamic {
		tx["maxFeePerGas"], tx["maxPriorityFeePerGas"] = hx(c.MaxFee), hx(c.Tip)
	} else {
		tx["gasPrice"] = hx(c.GasPrice)
	}
	if c.Access != nil || c.Dynamic {
		list := c.Access
		if list == nil {
			list = []Access{}
		}
		tx["accessLists"] = []any{list}
	}
	if c.Auths != nil {
		tx["authorizationList"] = c.Auths
	}
	return map[string]any{
		"env": map[string]string{"currentCoinbase": "0x2adc25665018aa1fe0e6bc666dac8fc2697ff9ba", "currentDifficulty": "0x0", "currentRandom": zero32,
			"currentGasLimit": "0x5f5e100", "currentNumber": "0x1", "currentTimestamp": "0x3e8", "currentBaseFee": hx(c.BaseFee), "currentExcessBlobGas": "0x0"},
		"pre": pre, "transaction": tx,
		"post": map[string]any{c.Fork: []any{post}},
	}
}

func (c *Case) programs() []*Program {
	var out []*Program
	for i := range c.Accounts {
		if c.Accounts[i].Raw == nil {
			out = append(out, &c.Accounts[i].Code)
		}
	}
	if c.To == "" {
		out = append(out, &c.Init)
	}
	return out
}

// Kinds names what the case is made of, to tell findings apart.
func (c *Case) Kinds() []string {
	seen := map[string]bool{}
	for _, p := range c.programs() {
		for _, s := range *p {
			seen[s.Kind] = true
		}
	}
	if len(c.Auths) > 0 {
		seen["authorization"] = true
	}
	if c.To == "" {
		seen["creation"] = true
	}
	var out []string
	for k := range seen {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

func (c *Case) clone() *Case {
	d := *c
	d.Accounts = append([]Account(nil), c.Accounts...)
	for i := range d.Accounts {
		d.Accounts[i].Code = append(Program(nil), d.Accounts[i].Code...)
	}
	d.Init = append(Program(nil), c.Init...)
	return &d
}
