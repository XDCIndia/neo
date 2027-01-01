// evmdiff makes random state tests and runs them on several EVMs. All must end in the same state.
//
//	evmdiff -worker geth=./geth-worker -worker xdc=./xdc-worker -command "xone=xone evm statetest --state.eth" -seconds 60
//
// Each difference is made as small as possible and saved as an official state test file, which every
// client's own tools can run. evmdiff does not say which EVM is wrong.
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"time"
)

func fatal(f string, a ...any) {
	fmt.Fprintf(os.Stderr, "evmdiff: "+f+"\n", a...)
	os.Exit(2)
}

// words splits a command. A JSON list is taken as it is, for paths with spaces.
func words(cmd string) []string {
	var out []string
	if json.Unmarshal([]byte(cmd), &out) != nil {
		out = strings.Fields(cmd)
	}
	return out
}

type list []string

func (l *list) String() string     { return strings.Join(*l, " ") }
func (l *list) Set(s string) error { *l = append(*l, s); return nil }

type Finding struct {
	Case    int               `json:"case"`
	Fork    string            `json:"fork"`
	Fields  []string          `json:"fields"`
	Kinds   []string          `json:"kinds"`
	File    string            `json:"file"`
	Results map[string]Result `json:"results"`
	diff    *Difference
}

type Report struct {
	Seed     uint64         `json:"seed"`
	Version  int            `json:"version"`
	First    int            `json:"first"`
	Cases    int            `json:"cases"`
	Seconds  float64        `json:"seconds"`
	EVMs     []string       `json:"evms"`
	Statuses map[string]int `json:"statuses"` // of the first EVM: shows that the tests do something
	Differ   int            `json:"differ"`
	Findings []Finding      `json:"findings"`
}

// A lane is one set of processes. Several lanes work side by side.
type lane []EVM

func (l lane) run(cases []*Case) [][]Result {
	out := make([][]Result, len(l))
	out[0] = l[0].Run(cases, make([]Result, len(cases))) // the others can check their files against it
	var wg sync.WaitGroup
	for i := range l[1:] {
		wg.Add(1)
		go func() { defer wg.Done(); out[i+1] = l[i+1].Run(cases, out[0]) }()
	}
	wg.Wait()
	rows := make([][]Result, len(cases))
	for c := range rows {
		for e := range l {
			rows[c] = append(rows[c], out[e][c])
		}
	}
	return rows
}

func main() {
	var workers, commands list
	flag.Var(&workers, "worker", "NAME=PROGRAM, an evmdiff worker. The first one fills in the expected results")
	flag.Var(&commands, "command", "NAME=COMMAND, something that works like `evm statetest FILE`")
	seed := flag.Uint64("seed", 1, "")
	first := flag.Int("first", 0, "number of the first case")
	count := flag.Int("cases", 1<<40, "")
	seconds := flag.Float64("seconds", 30, "")
	forks := flag.String("forks", "Cancun,Prague,Osaka", "")
	late := flag.Bool("late-eip2028", false, "before Prague, no data in the transaction but zeros: XDC has its own price for them")
	out := flag.String("out", ".", "folder for findings")
	most := flag.Int("findings", 5, "stop after so many different findings")
	lanes := flag.Int("lanes", max(1, runtime.NumCPU()/2), "sets of processes that work side by side")
	batch := flag.Int("batch", 100, "cases in one go")
	show := flag.Int("show", -1, "print this case as a state test, and do nothing else")
	flag.Parse()

	if *show >= 0 {
		b, _ := json.MarshalIndent(map[string]any{fmt.Sprintf("seed%d-case%d", *seed, *show): Generate(*seed, *show, strings.Split(*forks, ","), *late).StateTest(Result{})}, "", " ")
		fmt.Println(string(b))
		return
	}
	if len(workers) == 0 || len(workers)+len(commands) < 2 {
		fatal("needs at least one -worker, and two EVMs in all")
	}
	if err := os.MkdirAll(*out, 0o755); err != nil {
		fatal("%v", err)
	}
	tmp, err := os.MkdirTemp("", "evmdiff")
	if err != nil {
		fatal("%v", err)
	}
	defer os.RemoveAll(tmp)

	rep := Report{Seed: *seed, Version: VERSION, First: *first, Statuses: map[string]int{}, Findings: []Finding{}}
	open := func(n int) lane {
		var l lane
		dir := filepath.Join(tmp, fmt.Sprint(n))
		os.MkdirAll(dir, 0o755)
		for _, s := range workers {
			name, path, ok := strings.Cut(s, "=")
			if !ok {
				fatal("-worker %s: no =", s)
			}
			l = append(l, &worker{name: name, path: path})
		}
		for _, s := range commands {
			name, cmd, ok := strings.Cut(s, "=")
			if !ok || cmd == "" {
				fatal("-command %s: no command", s)
			}
			l = append(l, &command{name: name, argv: words(cmd), dir: dir})
		}
		return l
	}
	for _, e := range open(0) {
		rep.EVMs = append(rep.EVMs, e.Name())
	}

	started := time.Now()
	end := started.Add(time.Duration(*seconds * float64(time.Second)))
	var mu sync.Mutex
	next, stop := *first, false
	seen := map[string]bool{}
	var wg sync.WaitGroup
	for n := range *lanes {
		wg.Add(1)
		go func() {
			defer wg.Done()
			l := open(n)
			defer func() {
				for _, e := range l {
					e.Close()
				}
			}()
			for {
				mu.Lock()
				from, to := next, min(next+*batch, *first+*count)
				next = to
				halt := stop || from >= to || time.Now().After(end)
				mu.Unlock()
				if halt {
					return
				}
				var cases []*Case
				for i := from; i < to; i++ {
					cases = append(cases, Generate(*seed, i, strings.Split(*forks, ","), *late))
				}
				rows := l.run(cases)
				mu.Lock()
				rep.Cases += len(cases)
				for _, r := range rows {
					rep.Statuses[r[0].Status]++
				}
				mu.Unlock()
				for i, r := range rows {
					d := compare(r)
					if d == nil {
						continue
					}
					mu.Lock()
					rep.Differ++
					skip := stop
					mu.Unlock()
					if skip {
						return
					}
					still := func(cs []*Case) []bool {
						ok := make([]bool, len(cs))
						for j, r := range l.run(cs) {
							e := compare(r)
							ok[j] = e != nil && e.Key() == d.Key()
						}
						return ok
					}
					if !still(cases[i : i+1])[0] { // must happen twice
						continue
					}
					small := shrink(cases[i], still, 1500)
					key := d.Key() + strings.Join(small.Kinds(), ",")
					mu.Lock()
					if !seen[key] && !stop {
						seen[key] = true
						f := Finding{Case: cases[i].ID, Fork: small.Fork, Fields: d.Fields, Kinds: small.Kinds(), Results: map[string]Result{}, diff: d}
						for j, x := range l.run([]*Case{small})[0] {
							f.Results[l[j].Name()] = x
						}
						ref := f.Results[l[0].Name()]
						name := fmt.Sprintf("seed%d-case%d", *seed, f.Case)
						f.File = filepath.Join(*out, "statetest-"+name+".json")
						b, _ := json.MarshalIndent(map[string]any{name: small.StateTest(ref)}, "", " ")
						if err := os.WriteFile(f.File, b, 0o644); err != nil {
							fatal("%v", err)
						}
						rep.Findings = append(rep.Findings, f)
						stop = len(rep.Findings) >= *most
					}
					mu.Unlock()
				}
			}
		}()
	}
	wg.Wait()
	rep.Seconds = time.Since(started).Seconds()
	b, _ := json.MarshalIndent(rep, "", " ")
	fmt.Println(string(b))
}
