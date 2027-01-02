package main

import (
	"encoding/hex"
	"math/big"
	"math/rand/v2"
	"strconv"
)

// VERSION changes when the same seed gives other cases.
const VERSION = 1

var opcodes = map[string]byte{"STOP": 0, "ADD": 1, "MUL": 2, "SUB": 3, "DIV": 4, "SDIV": 5, "MOD": 6, "SMOD": 7, "ADDMOD": 8, "MULMOD": 9, "EXP": 10, "SIGNEXTEND": 11,
	"LT": 0x10, "GT": 0x11, "SLT": 0x12, "SGT": 0x13, "EQ": 0x14, "ISZERO": 0x15, "AND": 0x16, "OR": 0x17, "XOR": 0x18, "NOT": 0x19, "BYTE": 0x1a, "SHL": 0x1b, "SHR": 0x1c, "SAR": 0x1d, "CLZ": 0x1e,
	"KECCAK256": 0x20, "ADDRESS": 0x30, "BALANCE": 0x31, "ORIGIN": 0x32, "CALLER": 0x33, "CALLVALUE": 0x34, "CALLDATALOAD": 0x35, "CALLDATASIZE": 0x36, "CALLDATACOPY": 0x37, "CODESIZE": 0x38, "CODECOPY": 0x39,
	"GASPRICE": 0x3a, "EXTCODESIZE": 0x3b, "EXTCODECOPY": 0x3c, "RETURNDATASIZE": 0x3d, "RETURNDATACOPY": 0x3e, "EXTCODEHASH": 0x3f, "COINBASE": 0x41, "TIMESTAMP": 0x42, "NUMBER": 0x43, "GASLIMIT": 0x45,
	"CHAINID": 0x46, "SELFBALANCE": 0x47, "BASEFEE": 0x48, "POP": 0x50, "MLOAD": 0x51, "MSTORE": 0x52, "MSTORE8": 0x53, "SLOAD": 0x54, "SSTORE": 0x55, "JUMP": 0x56, "JUMPI": 0x57, "PC": 0x58, "MSIZE": 0x59,
	"GAS": 0x5a, "JUMPDEST": 0x5b, "TLOAD": 0x5c, "TSTORE": 0x5d, "MCOPY": 0x5e, "LOG0": 0xa0, "CREATE": 0xf0, "CALL": 0xf1, "CALLCODE": 0xf2, "RETURN": 0xf3, "DELEGATECALL": 0xf4, "CREATE2": 0xf5,
	"STATICCALL": 0xfa, "REVERT": 0xfd, "INVALID": 0xfe, "SELFDESTRUCT": 0xff}

// Left out on purpose, because XDC and Ethereum mean different things by them: PREVRANDAO, BLOBHASH,
// BLOBBASEFEE and the KZG precompile.

var arith = map[int][]string{1: {"ISZERO", "NOT"}, 3: {"ADDMOD", "MULMOD"},
	2: {"ADD", "MUL", "SUB", "DIV", "SDIV", "MOD", "SMOD", "EXP", "SIGNEXTEND", "LT", "GT", "SLT", "SGT", "EQ", "AND", "OR", "XOR", "BYTE", "SHL", "SHR", "SAR"}}

var one = big.NewInt(1)
var edges = func() []*big.Int {
	var out []*big.Int
	for _, n := range []int64{0, 1, 2, 5, 31, 32, 33, 255, 256, 257} {
		out = append(out, big.NewInt(n))
	}
	top := new(big.Int).Lsh(one, 256)
	out = append(out, new(big.Int).Sub(top, one), new(big.Int).Sub(top, big.NewInt(2)))
	for _, k := range []uint{31, 32, 63, 64, 127, 128, 160, 255} {
		p := new(big.Int).Lsh(one, k)
		out = append(out, new(big.Int).Sub(p, one), p, new(big.Int).Add(p, one))
	}
	return out
}()

// asm builds one snip.
type asm struct {
	b    []byte
	refs []int
}

func (a *asm) op(names ...string) *asm {
	for _, n := range names {
		c, ok := opcodes[n]
		if !ok {
			panic("no opcode " + n)
		}
		a.b = append(a.b, c)
	}
	return a
}
func (a *asm) raw(b ...byte) *asm { a.b = append(a.b, b...); return a }
func (a *asm) num(n uint64) *asm  { return a.big(new(big.Int).SetUint64(n)) }
func (a *asm) big(n *big.Int) *asm {
	b := n.Bytes()
	if len(b) == 0 {
		b = []byte{0}
	}
	return a.bytes(b)
}
func (a *asm) bytes(b []byte) *asm { a.b = append(append(a.b, 0x5f+byte(len(b))), b...); return a }
func (a *asm) addr(s string) *asm {
	b, err := hex.DecodeString(s[2:])
	if err != nil {
		panic(err)
	}
	return a.bytes(b)
}

// ref pushes a jump target; the target is given later with land.
func (a *asm) ref() int {
	a.b = append(a.b, 0x61, 0, 0)
	a.refs = append(a.refs, len(a.b)-2)
	return len(a.b) - 2
}
func (a *asm) land(at int) *asm {
	a.b[at], a.b[at+1] = byte(len(a.b)>>8), byte(len(a.b))
	return a.op("JUMPDEST")
}

// data puts bytes at the start of the memory.
func (a *asm) data(d []byte) *asm {
	for i := 0; i < len(d); i += 32 {
		w := make([]byte, 32)
		copy(w, d[i:])
		a.bytes(w).num(uint64(i)).op("MSTORE")
	}
	return a
}
func (a *asm) snip(kind string) Snip { return Snip{kind, a.b, a.refs} }

type gen struct {
	*rand.Rand
	prague, osaka bool
	depth         int
}

func chance(r *gen, p float64) bool { return r.Float64() < p }
func pick[T any](r *gen, x ...T) T  { return x[r.IntN(len(x))] }

func (r *gen) value() *big.Int {
	if chance(r, .7) {
		return pick(r, edges...)
	}
	b := make([]byte, pick(r, 1, 8, 20, 32))
	for i := range b {
		b[i] = byte(r.IntN(256))
	}
	return new(big.Int).SetBytes(b)
}

func (r *gen) offset(a *asm) *asm {
	if chance(r, .985) {
		return a.num(uint64(r.IntN(300)))
	}
	return a.big(pick(r, edges...))
}

func (r *gen) gas(a *asm) *asm {
	switch x := r.Float64(); {
	case x < .6:
		return a.op("GAS")
	case x < .8:
		return a.num(uint64(r.IntN(5000)))
	default:
		return a.num(uint64(r.IntN(400000)))
	}
}

func (r *gen) anyone() string {
	switch x := r.Float64(); {
	case x < .55:
		return pick(r, seeds.Contracts...)
	case x < .75:
		return pick(r, seeds.Signers...)
	case x < .85:
		return "0x" + "00000000000000000000000000000000000000" + pick(r, "01", "02", "04", "05", "09", "0b", "11", "12", "ff")
	case x < .9:
		return "0x2adc25665018aa1fe0e6bc666dac8fc2697ff9ba" // the coinbase
	default:
		return "0x00000000000000000000000000000000dead000" + strconv.Itoa(r.IntN(4)) // nobody
	}
}

func (r *gen) expr(a *asm, depth int) {
	if depth == 0 || chance(r, .2) {
		a.big(r.value())
		return
	}
	n := pick(r, 1, 2, 2, 2, 2, 2, 3)
	name := pick(r, arith[n]...)
	if n == 1 && r.osaka && chance(r, .5) {
		name = "CLZ"
	}
	for i := 0; i < n; i++ {
		r.expr(a, depth-1)
	}
	a.op(name)
}

func (r *gen) math() Snip { a := &asm{}; r.expr(a, 1+r.IntN(3)); return a.snip("math") }

func (r *gen) memory() Snip {
	a := &asm{}
	switch r.IntN(8) {
	case 0, 1:
		r.offset(a.big(r.value())).op(pick(r, "MSTORE", "MSTORE8"))
	case 2:
		r.offset(a).op(pick(r, "MLOAD", "CALLDATALOAD"))
	case 3:
		r.offset(r.offset(a)).op("KECCAK256")
	case 4:
		r.offset(r.offset(r.offset(a))).op(pick(r, "CALLDATACOPY", "CODECOPY", "MCOPY"))
	case 5:
		r.offset(a.big(r.value())).op("MSTORE")
		r.offset(r.offset(r.offset(a))).op("MCOPY")
	case 6:
		r.offset(r.offset(r.offset(a))).addr(r.anyone()).op("EXTCODECOPY")
	default: // copying past the end of the return data must fail, up to its end must not
		if chance(r, .2) {
			r.offset(a)
		} else {
			a.op("RETURNDATASIZE")
		}
		a.num(0).num(uint64(r.IntN(300))).op("RETURNDATACOPY")
	}
	return a.snip("memory")
}

func (r *gen) storage() Snip {
	a := &asm{}
	slot := uint64(r.IntN(5))
	switch r.IntN(7) {
	case 0, 1:
		a.num(slot).op("SLOAD")
	case 2, 3:
		a.num(uint64(r.IntN(3))).num(slot).op("SSTORE")
	case 4: // one slot through many values: the hard part of the gas and refund rules
		for _, v := range pick(r, []uint64{1, 2, 0, 3, 0}, []uint64{1, 0, 1}, []uint64{2, 2, 1, 0}, []uint64{0, 1, 0}) {
			a.num(v).num(slot).op("SSTORE")
		}
	case 5:
		a.num(uint64(r.IntN(3))).num(slot).op("TSTORE").num(slot).op("TLOAD")
		return a.snip("transient")
	default:
		a.num(slot).op("TLOAD")
		return a.snip("transient")
	}
	return a.snip("storage")
}

func (r *gen) info() Snip {
	a := &asm{}
	if chance(r, .6) {
		a.addr(r.anyone()).op(pick(r, "BALANCE", "EXTCODESIZE", "EXTCODEHASH"))
	} else {
		a.op(pick(r, "ADDRESS", "ORIGIN", "CALLER", "CALLVALUE", "CALLDATASIZE", "CODESIZE", "GASPRICE", "RETURNDATASIZE", "COINBASE", "TIMESTAMP", "NUMBER", "GASLIMIT", "CHAINID",
			"SELFBALANCE", "BASEFEE", "PC", "MSIZE", "GAS"))
	}
	return a.snip("info")
}

func (r *gen) flow() Snip {
	a := &asm{}
	if chance(r, .5) { // a loop that adds to a sum
		a.big(r.value()).num(uint64(1 + r.IntN(16)))
		start := len(a.b)
		a.op("JUMPDEST").raw(0x90).big(r.value()).op(pick(r, "ADD", "XOR", "MUL")).raw(0x90).num(1).raw(0x90).op("SUB").raw(0x80)
		at := a.ref()
		a.b[at], a.b[at+1] = byte(start>>8), byte(start)
		a.op("JUMPI", "POP")
		return a.snip("flow")
	}
	a.big(r.value()).big(r.value())
	at := a.ref()
	a.op("JUMPI").big(r.value()).op("ADD").land(at)
	return a.snip("flow")
}

func (r *gen) log() Snip {
	a := &asm{}
	n := r.IntN(5)
	for i := 0; i < n; i++ {
		a.big(r.value())
	}
	r.offset(r.offset(a)).raw(0xa0 + byte(n))
	return a.snip("log")
}

func (r *gen) sendValue(a *asm) *asm {
	if chance(r, .6) {
		return a.num(0)
	}
	return a.big(pick(r, one, big.NewInt(1000), new(big.Int).Lsh(one, 200)))
}

// callTo leaves the success flag and the size of the return data on the stack. `who` pushes the address
// and is told how many items the call has pushed before it.
func (r *gen) callTo(a *asm, who func(a *asm, pushed byte), inSize uint64) {
	pushed := byte(4)
	name := pick(r, "CALL", "CALL", "CALL", "STATICCALL", "DELEGATECALL", "CALLCODE")
	a.num(uint64(pick(r, 0, 32, 64))).num(uint64(r.IntN(200))).num(inSize).num(0)
	if name == "CALL" || name == "CALLCODE" {
		r.sendValue(a)
		pushed++
	}
	who(a, pushed)
	r.gas(a).op(name, "RETURNDATASIZE")
}

func (r *gen) call() Snip {
	a := &asm{}
	to := r.anyone()
	r.callTo(a, func(a *asm, _ byte) { a.addr(to) }, uint64(pick(r, 0, 4, 32, 100)))
	return a.snip("call")
}

func (r *gen) precompile() Snip {
	n := 1 + r.IntN(9)
	if r.prague && chance(r, .4) {
		n = 0x0b + r.IntN(7)
	}
	if r.osaka && chance(r, .1) {
		n = 0x100
	}
	var d []byte
	if list := seeds.Precompiles[strconv.Itoa(n)]; len(list) > 0 {
		d, _ = hex.DecodeString(pick(r, list...))
	}
	if n == 2 || n == 3 || n == 4 {
		d = make([]byte, pick(r, 0, 1, 55, 56, 63, 64, 65, 256))
		for i := range d {
			d[i] = byte(r.IntN(256))
		}
	}
	if len(d) > 0 && chance(r, .4) {
		switch r.IntN(3) {
		case 0:
			d[r.IntN(len(d))] ^= 1 << r.IntN(8)
		case 1:
			d = d[:r.IntN(len(d))]
		default:
			d = append(d, make([]byte, pick(r, 1, 32, 128))...)
		}
	}
	a := (&asm{}).data(d)
	r.callTo(a, func(a *asm, _ byte) { a.num(uint64(n)) }, uint64(len(d)))
	a.op("RETURNDATASIZE").num(0).num(0x600).op("RETURNDATACOPY", "RETURNDATASIZE").num(0x600).op("KECCAK256")
	return a.snip("precompile " + strconv.Itoa(n))
}

// deploy returns creation code for the program.
func deploy(code []byte) []byte {
	return append([]byte{0x61, byte(len(code) >> 8), byte(len(code)), 0x80, 0x60, 0x0c, 0x60, 0, 0x39, 0x60, 0, 0xf3}, code...)
}

func (r *gen) create() Snip {
	r.depth++
	defer func() { r.depth-- }()
	var d []byte
	switch x := r.Float64(); {
	case x < .6:
		d = deploy(r.program(6).Bytes())
	case x < .8:
		d = r.program(6).Bytes() // runs as creation code; what it returns becomes the code
	default: // code that may not be stored, endings of every kind, creation that deletes itself
		d, _ = hex.DecodeString(pick(r, "60ef60005360016000f3", "fe", "60006000fd", "61600160006000f3", "6160016000f3", "33ff", "30ff", "00", "600160005500"))
	}
	a := (&asm{}).data(d)
	kind, two := "create", chance(r, .4)
	if two {
		a.num(uint64(r.IntN(2)))
	}
	a.num(uint64(len(d))).num(0)
	if chance(r, .8) {
		a.num(0)
	} else {
		a.num(1)
	}
	if two {
		kind = "create2"
		a.op("CREATE2")
	} else {
		a.op("CREATE")
	}
	if chance(r, .7) {
		r.callTo(a, func(a *asm, pushed byte) { a.raw(0x80 + pushed) }, 0)
	}
	return a.snip(kind)
}

// missing tells how many bytes of data the last PUSH of some code lacks.
func missing(code []byte) int {
	i := 0
	for i < len(code) {
		if op := code[i]; op >= 0x60 && op <= 0x7f {
			i += int(op) - 0x5f
		}
		i++
	}
	return i - len(code)
}

func (r *gen) corner() Snip {
	a := &asm{}
	switch r.IntN(6) {
	case 0: // a jump into the data of a PUSH
		at := a.ref()
		a.num(1).op("ADD", "JUMP").land(at).raw(0x60, 0x5b)
		return a.snip("jump into push data")
	case 1:
		n := pick(r, 1000, 1015, 1023, 1024, 1025)
		for i := 0; i < n; i++ {
			a.raw(0x60, 1)
		}
		for i := 0; i < n; i++ {
			a.op("POP")
		}
		return a.snip("stack depth")
	case 2: // calls itself until the gas or the depth is used up
		a.num(0).num(0).num(0).num(0).num(0).op("ADDRESS", "GAS", "CALL")
		return a.snip("recursion")
	case 3:
		for i := 0; i < 1+r.IntN(12); i++ {
			a.raw(byte(r.IntN(256)))
		}
		for _, op := range []byte{0x44, 0x49, 0x4a} { // see the list of what is left out
			for i := range a.b {
				if a.b[i] == op {
					a.b[i] = 0x5b
				}
			}
		}
		// A PUSH at the end must have all its data here. Else it takes bytes of the next snip, the
		// rest of that snip means something else, and the data 0x4a becomes the instruction 0x4a.
		for n := missing(a.b); n > 0; n-- {
			a.raw(0x5b)
		}
		return a.snip("random bytes")
	case 4:
		a.num(uint64(pick(r, 1, 33))).num(uint64(r.IntN(2))).num(0).op("RETURNDATACOPY")
		return a.snip("end of return data")
	default:
		a.raw(0x80+byte(r.IntN(16)), 0x90+byte(r.IntN(16)))
		return a.snip("dup and swap")
	}
}

func (r *gen) ending() Snip {
	a := &asm{}
	switch x := r.Float64(); {
	case x < .08:
		return r.offset(a).num(0).op("REVERT").snip("revert")
	case x < .14:
		return a.addr(r.anyone()).op("SELFDESTRUCT").snip("selfdestruct")
	case x < .17:
		return a.op(pick(r, "INVALID", "STOP", "POP")).snip("end")
	}
	// What is on the stack goes to memory, then memory goes to a log and to the caller.
	for i := 0; i < 4; i++ {
		a.op("MSIZE", "MSTORE")
	}
	return a.op("MSIZE").num(0).op("LOG0", "MSIZE").num(0).op("RETURN").snip("show")
}

func (r *gen) program(most int) Program {
	p := Program{}
	// four items that `ending` can always take
	p = append(p, (&asm{}).num(0).num(0).num(0).num(0).snip("base"))
	for i := 1 + r.IntN(most); i > 0; i-- {
		var s Snip
		switch x := r.IntN(100); {
		case x < 18:
			s = r.math()
		case x < 30:
			s = r.memory()
		case x < 47:
			s = r.storage()
		case x < 55:
			s = r.info()
		case x < 61:
			s = r.flow()
		case x < 65:
			s = r.log()
		case x < 79:
			s = r.call()
		case x < 89:
			s = r.precompile()
		case x < 96:
			if r.depth < 2 {
				s = r.create()
			} else {
				s = r.call()
			}
		default:
			s = r.corner()
		}
		p = append(p, s)
	}
	return append(p, r.ending())
}

// Generate makes case `id` of `seed`. It depends on nothing else but the rules to keep to.
//
// lateEIP2028 is for XDC, where a data byte that is not zero costs 68 gas until Prague, and not 16. So
// before Prague the transaction carries zeros only and creates no contract. Contracts still do.
func Generate(seed uint64, id int, forks []string, lateEIP2028 bool) *Case {
	r := &gen{Rand: rand.New(rand.NewPCG(seed^VERSION<<56, uint64(id)))}
	c := &Case{ID: id, Fork: pick(r, forks...), BaseFee: uint64(pick(r, 0, 7, 7, 1000)), Gas: uint64(pick(r, 100_000, 400_000, 1_000_000, 3_000_000, 3_000_000, 8_000_000))}
	if chance(r, .08) {
		c.Gas = uint64(21000 + r.IntN(60000))
	}
	r.prague, r.osaka = c.Fork != "Cancun", c.Fork == "Osaka"
	plainData := lateEIP2028 && !r.prague
	rich := new(big.Int).Lsh(one, 80)
	c.Accounts = []Account{{Addr: seeds.Sender, Balance: rich}}
	for _, a := range seeds.Contracts {
		acc := Account{Addr: a, Balance: big.NewInt(int64(pick(r, 0, 1, 5000))), Nonce: uint64(pick(r, 0, 1, 1)), Storage: map[uint64]uint64{}, Code: r.program(14)}
		for i := 0; i < r.IntN(5); i++ {
			acc.Storage[uint64(r.IntN(5))] = uint64(1 + r.IntN(3))
		}
		c.Accounts = append(c.Accounts, acc)
	}
	for _, a := range seeds.Signers[1:] {
		acc := Account{Addr: a, Balance: big.NewInt(int64(pick(r, 0, 1, 5000))), Nonce: uint64(pick(r, 0, 0, 1)), Raw: []byte{}}
		if r.prague && chance(r, .4) { // already delegated
			t, _ := hex.DecodeString(pick(r, append([]string{"0x0000000000000000000000000000000000000002"}, append(seeds.Contracts, seeds.Signers...)...)...)[2:])
			acc.Raw = append([]byte{0xef, 1, 0}, t...)
		}
		if acc.Balance.Sign() > 0 || acc.Nonce > 0 || len(acc.Raw) > 0 { // an empty account cannot be in the state
			c.Accounts = append(c.Accounts, acc)
		}
	}

	switch x := r.Float64(); {
	case x < .8:
		c.To = pick(r, seeds.Contracts...)
	case x < .9 || plainData:
		c.To = r.anyone()
	default:
		c.Init = r.program(14)
	}
	c.Data = make([]byte, pick(r, 0, 4, 32, 100, 1500))
	for i := range c.Data {
		if !plainData && chance(r, .6) {
			c.Data[i] = byte(r.IntN(256))
		}
	}
	c.Value = uint64(pick(r, 0, 0, 1, 1000))
	c.GasPrice = c.BaseFee + uint64(pick(r, 0, 1, 10))
	kind := r.IntN(4)
	if kind > 0 {
		for i := r.IntN(4); i > 0; i-- {
			a := Access{Address: r.anyone(), Keys: []string{}}
			for j := r.IntN(4); j > 0; j-- {
				a.Keys = append(a.Keys, "0x"+hex.EncodeToString(new(big.Int).SetUint64(uint64(r.IntN(5))).FillBytes(make([]byte, 32))))
			}
			c.Access = append(c.Access, a)
		}
		if c.Access == nil {
			c.Access = []Access{}
		}
	}
	if kind > 1 {
		c.Dynamic, c.Tip = true, uint64(pick(r, 0, 1, 5))
		c.MaxFee = c.BaseFee + c.Tip + uint64(pick(r, 0, 0, 100))
	}
	if kind == 3 && r.prague && c.To != "" {
		for i := 1 + r.IntN(4); i > 0; i-- {
			a := pick(r, seeds.Auths...)
			if chance(r, .05) {
				a.S = pick(r, "0x0", "0x7fffffffffffffffffffffffffffffff5d576e7357a4501ddfe92f46681b20a1")
			}
			c.Auths = append(c.Auths, a)
		}
	}
	// Transactions that must be refused
	if chance(r, .02) {
		switch r.IntN(4) {
		case 0:
			c.Nonce = 1
		case 1:
			c.Gas = uint64(r.IntN(21000))
		case 2:
			c.Accounts[0].Balance = big.NewInt(1000)
		default:
			c.MaxFee, c.GasPrice = 0, 0
		}
	}
	return c
}
