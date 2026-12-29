#!/usr/bin/env bash
# Runs one official state test file. Prints a JSON list of {name, pass, fork, error}.
exec "${NEO_BIN:-xone}" evm statetest --state.eth "$1"
