package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"
)

// Result is what one EVM says about one case. An empty field means that this EVM does not tell it.
type Result struct {
	Name   string `json:"name"`
	Root   string `json:"root"`
	Logs   string `json:"logs"`
	Gas    uint64 `json:"gas"`
	Status string `json:"status"`
	Output string `json:"output"`
	Error  string `json:"error"`
}

// An EVM runs cases and returns one result for each, in the same order.
type EVM interface {
	Name() string
	Run(cases []*Case, want []Result) []Result
	Close()
}

const patience = 30 * time.Second // for one case

// ---- a worker: a program that stays, one test on a line in, one result on a line out

type worker struct {
	name, path string
	cmd        *exec.Cmd
	in         io.WriteCloser
	out        chan []byte
	errs       *tail
}

// tail keeps the last bytes of what a program writes.
type tail struct{ b []byte }

func (t *tail) Write(p []byte) (int, error) {
	t.b = append(t.b, p...)
	if len(t.b) > 4000 {
		t.b = append([]byte(nil), t.b[len(t.b)-2000:]...)
	}
	return len(p), nil
}

func (w *worker) Name() string { return w.name }

func (w *worker) start() error {
	w.cmd, w.errs = exec.Command(w.path), &tail{}
	w.cmd.Stderr = w.errs
	var err error
	if w.in, err = w.cmd.StdinPipe(); err != nil {
		return err
	}
	stdout, err := w.cmd.StdoutPipe()
	if err != nil {
		return err
	}
	if err = w.cmd.Start(); err != nil {
		return err
	}
	out := make(chan []byte, 64)
	w.out = out
	go func() {
		r := bufio.NewReaderSize(stdout, 1<<16)
		for {
			line, err := r.ReadBytes('\n')
			if err != nil {
				close(out)
				return
			}
			out <- line
		}
	}()
	return nil
}

func (w *worker) Close() {
	if w.cmd != nil {
		w.in.Close()
		w.cmd.Process.Kill()
		for range w.out {
		}
		w.cmd.Wait()
		w.cmd = nil
	}
}

func (w *worker) Run(cases []*Case, _ []Result) []Result {
	out := make([]Result, len(cases))
	for i := 0; i < len(cases); {
		if w.cmd == nil {
			if err := w.start(); err != nil {
				fatal("%s does not start: %v", w.name, err)
			}
		}
		go func(in io.Writer, rest []*Case) {
			b := bufio.NewWriterSize(in, 1<<16)
			e := json.NewEncoder(b)
			for _, c := range rest {
				if e.Encode(map[string]any{"t": c.StateTest(Result{})}) != nil {
					return // the worker is dead; the reader below sees that too
				}
			}
			b.Flush()
		}(w.in, cases[i:])
		for ; i < len(cases); i++ {
			bad := ""
			select {
			case line, ok := <-w.out:
				if !ok {
					bad = "crash"
				} else if err := json.Unmarshal(line, &out[i]); err != nil {
					bad = "crash"
				}
			case <-time.After(patience):
				bad = "timeout"
			}
			if bad != "" { // this case is to blame; the ones after it run in a new process
				w.Close()
				out[i] = Result{Status: bad, Error: string(w.errs.b)}
				i++
				break
			}
		}
	}
	return out
}

// ---- a command in the style of `evm statetest FILE`: prints [{name, pass, stateRoot, error}],
// or like `revme statetest --json-outcome`: one object on a line, with more in it

type command struct {
	name string
	argv []string
	dir  string
}

func (c *command) Name() string { return c.name }
func (c *command) Close()       {}

func (c *command) Run(cases []*Case, want []Result) []Result {
	out := c.once(cases, want)
	for i := range out { // no row: the command may have died on another case, so ask again for this one alone
		if out[i].Status == "missing" {
			if len(cases) > 1 {
				out[i] = c.once(cases[i:i+1], want[i:i+1])[0]
			}
			if out[i].Status == "missing" {
				out[i].Status = "crash"
			}
		}
	}
	return out
}

func (c *command) once(cases []*Case, want []Result) []Result {
	tests := map[string]any{}
	for i, x := range cases {
		tests[fmt.Sprint(i)] = x.StateTest(want[i])
	}
	path := filepath.Join(c.dir, "evmdiff-"+c.name+".json")
	b, _ := json.Marshal(tests)
	if err := os.WriteFile(path, b, 0o644); err != nil {
		fatal("%v", err)
	}
	ctx, stop := context.WithTimeout(context.Background(), patience+time.Duration(len(cases))*time.Second/4)
	defer stop()
	cmd := exec.CommandContext(ctx, c.argv[0], append(c.argv[1:len(c.argv):len(c.argv)], path)...)
	var stdout, stderr bytes.Buffer
	cmd.Stdout, cmd.Stderr, cmd.WaitDelay = &stdout, &stderr, time.Second
	runErr := cmd.Run()

	errs := &tail{}
	errs.Write(stderr.Bytes())
	out := make([]Result, len(cases))
	for i := range out {
		out[i] = Result{Status: "missing", Error: fmt.Sprintf("%v: %s", runErr, errs.b)}
		if ctx.Err() != nil && len(cases) == 1 {
			out[i].Status = "timeout"
		}
	}
	for _, r := range append(rows(stdout.Bytes()), rows(stderr.Bytes())...) {
		var i int
		if _, err := fmt.Sscan(r.Name+r.Test, &i); err != nil || i < 0 || i >= len(out) {
			continue
		}
		x := Result{Root: strings.ToLower(r.StateRoot), Error: r.Error + r.ErrorMsg}
		if how, _, _ := strings.Cut(r.EvmResult, ":"); ends[how] != "" {
			x.Status, x.Logs, x.Gas = ends[how], strings.ToLower(r.LogsRoot), r.GasUsed
		}
		if r.Pass {
			x.Root, x.Logs = want[i].Root, want[i].Logs
		} else if x.Status == "" && (x.Root == want[i].Root || x.Root == "") {
			x.Status = "not passed" // the root fits, so it is the logs, or a reason of its own
		}
		out[i] = x
	}
	return out
}

// ends translates how revme says that a transaction ended.
var ends = map[string]string{"Success": "ok", "Revert": "revert", "Halt": "fail"}

type row struct {
	Name, Test, StateRoot, LogsRoot, Error, ErrorMsg, EvmResult string
	GasUsed                                                     uint64
	Pass                                                        bool
}

func rows(text []byte) []row {
	var out []row
	from, to := bytes.IndexByte(text, '['), bytes.LastIndexByte(text, ']')
	if from >= 0 && to > from && json.Unmarshal(text[from:to+1], &out) == nil {
		return out
	}
	out = nil
	for _, line := range bytes.Split(text, []byte("\n")) {
		var r row
		if line = bytes.TrimSpace(line); len(line) > 0 && line[0] == '{' && json.Unmarshal(line, &r) == nil && r.Test != "" {
			out = append(out, r)
		}
	}
	return out
}
