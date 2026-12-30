# Playbooks

A test plan for a private XDPoS network, as a JSON file. No Python is needed.

    python3 neo.py --sim xdpos/playbook --client xdc,xone --set plan=my-plan.json

Without `plan`, all files in `simulators/xdpos/playbook/plans/` run. `rolling-restart.json` is a good start.

```json
{
  "name": "one node stops",
  "plan": {"task": "sequence", "timeout": 300, "tasks": [
    {"task": "wait_blocks", "block": 10, "final": true},
    {"task": "pause", "node": 3},
    {"task": "wait_blocks", "title": "three of four go on", "count": 5, "node": [0, 1, 2]}],
    "cleanup": [{"task": "resume", "node": 3}]}
}
```

`network` (see below) and `variables` are optional. A mistake in a plan is reported before a node starts.

| Task | Settings | What it does |
|---|---|---|
| `wait_blocks` | `count` or `block`, `final`, `node` | Wait until the nodes have that many new blocks, or that height |
| `rpc` | `method`, `params`, `node`, `error` | One call. With `error: true` it must fail |
| `check` | `that`, `text` | Fail if `that` is false |
| `same_block` | `block`, `node` | The nodes have the same block; the default is the lowest head |
| `partition` | `groups` | Cut the links between groups of nodes: `[[0, 1], [2, 3]]` |
| `heal` | | Connect all nodes again |
| `pause`, `resume`, `crash`, `start` | `node` | `crash` is SIGKILL; the data stays |
| `sleep`, `set` | `seconds`; `value` | |

| Control | Meaning |
|---|---|
| `sequence` | `tasks`, one after the other. `cleanup` always runs, also after a failure |
| `concurrent` | `tasks` at the same time. All must pass |
| `background` | `tasks` that go on while the plan continues. They must pass before the plan can |
| `matrix` | `tasks` once for each of `values`, in the variable named by `as` |
| `retry` | `run`, up to `times` times, with `pause` seconds between |
| `expect_failure` | `run` must end with a `FAIL`. Another kind of error does not count |

Every task can have `title`, `timeout` in seconds, and `save`, the variable that gets its result.
`node` is a number, a list, `"validators"` or `"all"` (the default where it makes sense).

`{"$": "height > 20 and len(peers) == 3"}` in a setting is an expression. It knows the variables,
arithmetic, comparisons, `and`, `or`, `not`, `in`, `[...]`, and the functions `len`, `min`, `max`,
`sum`, `abs`, `num` (hex to number) and `set`. Nothing else is allowed.

# Networks

The simulators `xdpos/twins`, `xdpos/chaos`, `xdpos/sync`, `xdpos/playbook` and `load/tx` take their network from a file:

    python3 neo.py --sim xdpos/chaos --client xdc,xone --set network=net.json

```json
{"period": 1, "timeout": 10,
 "participants": [{"client": "xdc", "role": "validator", "count": 3}, {"client": "xone", "role": "validator"}],
 "matrix": {"client": ["xdc", "xone"], "role": ["follower"]}}
```

`matrix` adds one participant for each combination of its lists. A participant has `client`, `role`
(`validator` or `follower`), `count`, and `env` with extra `HIVE_*` variables. Every client must also be in `--client`. Without a file, three validators are
`xdc` and the fourth is another client that can be one.
