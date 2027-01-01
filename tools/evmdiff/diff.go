package main

import (
	"fmt"
	"sort"
	"strings"
)

// Difference is how the EVMs differ on a case. Two cases with the same Key show the same kind of difference.
type Difference struct {
	Fields []string // root, logs, gas, status, output
	Groups []int    // for each EVM the number of the first one that gave the same answer
}

func (d *Difference) Key() string { return strings.Join(d.Fields, ",") + fmt.Sprint(d.Groups) }

func same(a, b *Result) []string {
	var bad []string
	diff := func(name, x, y string) {
		if x != "" && y != "" && x != y {
			bad = append(bad, name)
		}
	}
	sa, sb := a.Status, b.Status
	// A command tells its status only if something is wrong; a worker always does.
	wrong := func(s string) bool { return s == "crash" || s == "timeout" || s == "not passed" }
	if wrong(sa) != wrong(sb) || sa != "" && sb != "" && sa != sb {
		bad = append(bad, "status")
	}
	diff("root", a.Root, b.Root)
	diff("logs", a.Logs, b.Logs)
	diff("output", a.Output, b.Output)
	if sa != "" && sb != "" && !wrong(sa) && !wrong(sb) && a.Gas != b.Gas {
		bad = append(bad, "gas")
	}
	return bad
}

// compare returns nil if all results agree.
func compare(rs []Result) *Difference {
	fields := map[string]bool{}
	groups := make([]int, len(rs))
	for i := range rs {
		groups[i] = i
		for j := 0; j < i; j++ {
			bad := same(&rs[i], &rs[j])
			if len(bad) == 0 && groups[i] == i {
				groups[i] = groups[j]
			}
			for _, f := range bad {
				fields[f] = true
			}
		}
	}
	if len(fields) == 0 {
		return nil
	}
	d := &Difference{Groups: groups}
	for f := range fields {
		d.Fields = append(d.Fields, f)
	}
	sort.Strings(d.Fields)
	return d
}

// shrink looks for the smallest case that still fails in the same way. `still` must ask for the same
// difference, not for any, or the search ends at another bug.
func shrink(c *Case, still func([]*Case) []bool, budget int) *Case {
	try := func(ds ...*Case) int { // the first that still fails, or -1
		if budget <= 0 || len(ds) == 0 {
			return -1
		}
		budget -= len(ds)
		for i, ok := range still(ds) {
			if ok {
				return i
			}
		}
		return -1
	}
	for changed := true; changed && budget > 0; {
		changed = false
		for p := range c.programs() {
			for size := len(*c.programs()[p]); size > 0; size /= 2 {
				for at := 0; at < len(*c.programs()[p]); { // remove snips, many at a time
					var ds []*Case
					var ats []int
					for a := at; a < len(*c.programs()[p]) && len(ds) < 8; a += size {
						d := c.clone()
						q := d.programs()[p]
						end := min(a+size, len(*q))
						*q = append((*q)[:a:a], (*q)[end:]...)
						ds, ats = append(ds, d), append(ats, a)
					}
					if i := try(ds...); i >= 0 {
						c, at, changed = ds[i], ats[i], true
					} else {
						at = ats[len(ats)-1] + size
					}
				}
			}
		}
		simpler := []func(*Case){
			func(d *Case) { d.Data = nil }, func(d *Case) { d.Value = 0 }, func(d *Case) { d.Access = nil }, func(d *Case) { d.Auths = nil },
			func(d *Case) { d.Access, d.Auths, d.Dynamic = nil, nil, false }, func(d *Case) { d.BaseFee = 0 }}
		for i := range c.Auths {
			simpler = append(simpler, func(d *Case) { d.Auths = append(append([]Auth(nil), d.Auths[:i]...), d.Auths[i+1:]...) })
		}
		for i := len(c.Accounts) - 1; i > 0; i-- {
			simpler = append(simpler, func(d *Case) { d.Accounts = append(d.Accounts[:i:i], d.Accounts[i+1:]...) })
		}
		for i := range c.Accounts {
			simpler = append(simpler, func(d *Case) {
				if i < len(d.Accounts) {
					d.Accounts[i].Storage = nil
				}
			})
		}
		for _, f := range simpler {
			d := c.clone()
			n := len(d.Auths)
			before := fmt.Sprint(d.StateTest(Result{}))
			func() {
				defer func() { _ = recover() }() // the list may be shorter by now
				f(d)
			}()
			if fmt.Sprint(d.StateTest(Result{})) != before && !(n > 0 && d.Auths != nil && len(d.Auths) == 0) && try(d) == 0 {
				c, changed = d, true
			}
		}
	}
	return c
}
