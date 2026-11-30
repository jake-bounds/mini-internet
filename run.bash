#!/usr/bin/env bash

uv run mini-internet --verbose "$@" | jq --unbuffered -r '
    if .event == "forward" then
        "\(.device): Forwarded \(.msg_type) \(.msg_id) to \(.next_hop) (source \(.source))"
    elif .event == "receive" and .next_hop == null then
        "\(.device): Received \(.msg_type) \(.msg_id) from \(.source)"
    elif .event == "drop" then
        "\(.device): Dropped \(.msg_type // "packet") (\(.reason))"
    else empty end
    '