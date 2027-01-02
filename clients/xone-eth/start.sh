#!/usr/bin/env bash
# The same binary and the same script as `xone`. With /jwt.hex it runs as an Ethereum node.
exec bash "$(dirname "$0")/../xone/start.sh"
