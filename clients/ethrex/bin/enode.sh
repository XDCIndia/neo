#!/usr/bin/env bash
# Prints the enode URL of the running client.
set -e
curl -sf -H 'content-type: application/json' -d '{"jsonrpc":"2.0","id":1,"method":"admin_nodeInfo","params":[]}' \
  "http://${NEO_IP:-127.0.0.1}:${NEO_RPC_PORT:-8545}" | grep -o 'enode://[^"?]*' | head -1
