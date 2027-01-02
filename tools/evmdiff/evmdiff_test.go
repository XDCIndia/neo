package main

import (
	"bufio"
	"bytes"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"strings"
	"testing"
	"time"
)

var allForks = []string{"Cancun", "Prague", "Osaka"}

func text(c *Case) string { b, _ := json.Marshal(c.StateTest(Result{})); return string(b) }

func TestSameSeedSameCase(t *testing.T) {
	seen := map[string]bool{}
	for i := range 300 {
		a := text(Generate(7, i, allForks, false))
		if a != text(Generate(7, i, allForks, false)) {
			t.Fatalf("case %d is not always the same", i)
		}
		seen[a] = true
	}
	if len(seen) != 300 || text(Generate(7, 1, allForks, false)) == text(Generate(8, 1, allForks, false)) {
		t.Fatal("cases repeat")
	}
}

func TestEveryKindAppears(t *testing.T) {
	n := map[string]int{}
	for i := range 3000 {
		for _, k := range Generate(1, i, allForks, false).Kinds() {
			n[k]++
		}
	}
	for _, k := range strings.Split("math memory storage transient info flow log call create create2 authorization creation revert selfdestruct show recursion", " ") {
		if n[k] < 20 {
			t.Errorf("%s appears in %d of 3000 cases", k, n[k])
		}
	}
	for _, a := range []int{1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15, 16, 17, 256} {
		if n[fmt.Sprint("precompile ", a)] < 5 {
			t.Errorf("precompile %d appears in %d of 3000 cases", a, n[fmt.Sprint("precompile ", a)])
		}
	}
}

// Jump targets move when snips go away: each REF must still point to a JUMPDEST.
func TestJumpsSurviveRemoval(t *testing.T) {
	for i := range 500 {
		for _, p := range Generate(3, i, allForks, false).programs() {
			for cut := range *p {
				q := append(append(Program{}, (*p)[:cut]...), (*p)[cut+1:]...)
				code, at := q.Bytes(), 0
				for _, s := range q {
					for _, r := range s.Refs {
						to := int(code[at+r])<<8 + int(code[at+r+1])
						if s.Kind != "jump into push data" && code[to] != 0x5b {
							t.Fatalf("case %d: %s jumps to 0x%x", i, s.Kind, code[to])
						}
					}
					at += len(s.Code)
				}
			}
		}
	}
}

func TestLateEIP2028(t *testing.T) {
	for i := range 2000 {
		c := Generate(1, i, allForks, true)
		if c.Fork == "Cancun" && (c.To == "" || len(bytes.Trim(c.Data, "\x00")) > 0) {
			t.Fatalf("case %d has data that XDC prices in its own way", i)
		}
	}
}

// fake answers from the test itself. `lie` may change the answer.
type fake struct {
	name string
	lie  func(*Case, *Result)
	runs int
}

func (f *fake) Name() string { return f.name }
func (f *fake) Close()       {}
func (f *fake) Run(cs []*Case, _ []Result) []Result {
	f.runs += len(cs)
	var out []Result
	for _, c := range cs {
		r := Result{Root: "0x" + hex.EncodeToString([]byte(c.Fork)), Logs: "0x1", Gas: 21000, Status: "ok", Output: "0x2"}
		if f.lie != nil {
			f.lie(c, &r)
		}
		out = append(out, r)
	}
	return out
}

func has(c *Case, kind string) bool {
	return strings.Contains(","+strings.Join(c.Kinds(), ",")+",", ","+kind+",")
}

func TestShrinkKeepsOnlyTheCause(t *testing.T) {
	l := lane{&fake{name: "good"}, &fake{name: "bad", lie: func(c *Case, r *Result) {
		if has(c, "transient") && has(c, "log") {
			r.Gas++
		}
	}}}
	found := 0
	for i := 0; found < 5; i++ {
		c := Generate(1, i, allForks, false)
		d := compare(l.run([]*Case{c})[0])
		if d == nil {
			continue
		}
		found++
		if d.Key() != "gas[0 1]" {
			t.Fatal(d.Key())
		}
		small := shrink(c, func(cs []*Case) []bool {
			ok := make([]bool, len(cs))
			for j, r := range l.run(cs) {
				e := compare(r)
				ok[j] = e != nil && e.Key() == d.Key()
			}
			return ok
		}, 3000)
		if k := strings.Join(small.Kinds(), ","); k != "log,transient" {
			t.Errorf("case %d: left with %s", i, k)
		}
	}
}

func TestCompare(t *testing.T) {
	ok := Result{Root: "a", Logs: "b", Gas: 1, Status: "ok", Output: "c"}
	with := func(f func(*Result)) Result { r := ok; f(&r); return r }
	for _, x := range []struct {
		r    Result
		want string
	}{
		{ok, ""},
		{Result{Root: "a", Logs: "b"}, ""}, // a command that says less
		{Result{Root: "x"}, "root[0 1]"},
		{Result{Root: "a", Status: "not passed"}, "status[0 1]"},
		{with(func(r *Result) { r.Gas = 2 }), "gas[0 1]"},
		{with(func(r *Result) { r.Logs, r.Output = "x", "y" }), "logs,output[0 1]"},
	} {
		got := ""
		if d := compare([]Result{ok, x.r}); d != nil {
			got = d.Key()
		}
		if got != x.want {
			t.Errorf("%+v: %q, want %q", x.r, got, x.want)
		}
	}
	if d := compare([]Result{ok, {Root: "a", Logs: "b"}, {Root: "x"}}); d == nil || fmt.Sprint(d.Groups) != "[0 0 2]" {
		t.Error(d)
	}
	if d := compare([]Result{ok, {Status: "crash"}}); d == nil {
		t.Error("a crash is not seen")
	}
}

// ---- real processes: this test binary plays the worker and the command

func TestMain(m *testing.M) {
	switch os.Getenv("EVMDIFF_PLAY") {
	case "worker":
		in := bufio.NewReader(os.Stdin)
		for n := 0; ; n++ {
			line, err := in.ReadString('\n')
			if err != nil {
				return
			}
			if strings.Contains(line, `"gasLimit":["0xdead"]`) {
				fmt.Fprintln(os.Stderr, "played dead")
				os.Exit(3)
			}
			fmt.Printf(`{"root":"r%d","status":"ok"}`+"\n", len(line))
		}
	case "command":
		b, _ := os.ReadFile(os.Args[len(os.Args)-1])
		tests := map[string]struct {
			Transaction struct{ GasLimit []string }
			Post        map[string][]struct{ Hash string }
		}{}
		if err := json.Unmarshal(b, &tests); err != nil {
			panic(err)
		}
		var rows []map[string]any
		for name, x := range tests {
			switch x.Transaction.GasLimit[0] {
			case "0xdead":
				os.Exit(3)
			case "0xbad":
				rows = append(rows, map[string]any{"name": name, "pass": false, "stateRoot": "0xother", "error": "post state root mismatch"})
			case "0x1095": // logs only
				for _, p := range x.Post {
					rows = append(rows, map[string]any{"name": name, "pass": false, "stateRoot": p[0].Hash, "error": "logs"})
				}
			default:
				rows = append(rows, map[string]any{"name": name, "pass": true, "stateRoot": "0xok"})
			}
		}
		json.NewEncoder(os.Stdout).Encode(rows)
	default:
		os.Exit(m.Run())
	}
}

func cases(gas ...uint64) []*Case {
	var out []*Case
	for i, g := range gas {
		c := Generate(1, i, allForks, false)
		c.Gas = g
		out = append(out, c)
	}
	return out
}

func TestWorkerDiesAndTheRestGoesOn(t *testing.T) {
	t.Setenv("EVMDIFF_PLAY", "worker")
	w := &worker{name: "w", path: os.Args[0]}
	defer w.Close()
	start := time.Now()
	rs := w.Run(cases(1, 2, 0xdead, 4, 0xdead, 6), nil)
	for i, want := range []string{"ok", "ok", "crash", "ok", "crash", "ok"} {
		if rs[i].Status != want {
			t.Errorf("case %d: %+v, want %s", i, rs[i], want)
		}
	}
	if !strings.Contains(rs[2].Error, "played dead") {
		t.Errorf("the last words are lost: %q", rs[2].Error)
	}
	if time.Since(start) > 10*time.Second {
		t.Error("too slow")
	}
}

func TestCommand(t *testing.T) {
	t.Setenv("EVMDIFF_PLAY", "command")
	c := &command{name: "c", argv: []string{os.Args[0]}, dir: t.TempDir()}
	good := Result{Root: "0xok", Logs: "0x1", Gas: 5, Status: "ok"}
	want := []Result{good, good, good, good}
	rs := c.Run(cases(1, 0xbad, 0x1095, 0xdead), want)
	var got []string
	for i := range rs {
		k := "same"
		if d := compare([]Result{want[i], rs[i]}); d != nil {
			k = strings.Join(d.Fields, ",")
		}
		got = append(got, k)
	}
	if s := strings.Join(got, " "); s != "same root status status" {
		t.Errorf("%s: %+v", s, rs)
	}
}

func TestWords(t *testing.T) {
	if a, b := words("x --y z"), words(`["/a b/x", "z"]`); len(a) != 3 || len(b) != 2 || b[0] != "/a b/x" {
		t.Error(a, b)
	}
}

func TestRevmeLines(t *testing.T) {
	text := "\nRunning tests in x.json...\n" +
		`{"stateRoot":"0xa","logsRoot":"0xb","output":"0x","gasUsed":7,"pass":false,"errorMsg":"state root mismatch: got [1]","evmResult":"Halt: OutOfGas","fork":"OSAKA","test":"3","d":0}` +
		"\n{not json}\nAll tests passed!\n"
	rs := rows([]byte(text))
	if len(rs) != 1 || rs[0].Test != "3" || rs[0].GasUsed != 7 || rs[0].EvmResult != "Halt: OutOfGas" {
		t.Errorf("%+v", rs)
	}
	if rs := rows([]byte(`x [{"name":"1","pass":true}] 1 passed`)); len(rs) != 1 || !rs[0].Pass {
		t.Errorf("%+v", rs)
	}
}

func TestRefusalIsExpected(t *testing.T) {
	c := Generate(1, 1, allForks, false)
	for status, want := range map[string]bool{"refused": true, "ok": false, "fail": false} {
		b, _ := json.Marshal(c.StateTest(Result{Root: "0xa", Logs: "0xb", Status: status}))
		if strings.Contains(string(b), "expectException") != want {
			t.Errorf("%s: %s", status, b)
		}
	}
}

// Seed 130, case 2900454 ran BLOBBASEFEE, because a PUSH9 at the end of random bytes took a byte of the next snip.
func TestRandomBytesEndWithAWholeInstruction(t *testing.T) {
	if got := missing([]byte{0x68, 0x36, 0x2e}); got != 7 {
		t.Fatalf("a PUSH9 with 2 bytes lacks %d, want 7", got)
	}
	if got := missing([]byte{0x60, 0x68}); got != 0 {
		t.Fatalf("data that looks like a PUSH: %d, want 0", got)
	}
	seen := 0
	for id := 0; id < 3000; id++ {
		for _, p := range Generate(7, id, []string{"Prague"}, false).programs() {
			for _, s := range *p {
				if s.Kind != "random bytes" {
					continue
				}
				seen++
				if n := missing(s.Code); n != 0 {
					t.Fatalf("case %d: %x lacks %d bytes", id, s.Code, n)
				}
			}
		}
	}
	if seen < 50 {
		t.Fatalf("only %d snips of random bytes", seen)
	}
}
