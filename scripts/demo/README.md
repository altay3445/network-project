# Demo scripts

Each `.txt` file feeds the input of one **human** player (`--script FILE`). A line is consumed
only when it is that player's turn. `#` lines are comments; `pause N` (script-only) keeps the
player silent for N seconds, used to rehearse the time limit (Rule 3).

Run from the repository root (two terminals). Use `--port` to pick another port.

## Auto mode (human = B / client, bot = A / server, traps and pretending off)

    python -m tcpgame server --player bot --traps off --pretend off --seed 1
    python -m tcpgame client --script scripts/demo/auto/case1_normal.txt

Case 4 needs `--bot-len 30` on the bot and `--time-limit 3` on the server:

    python -m tcpgame server --player bot --traps off --pretend off --seed 1 --bot-len 30 --time-limit 3
    python -m tcpgame client --script scripts/demo/auto/case4_rwnd.txt

Case 6 cannot occur in auto mode (see `auto/case6_note.txt`).

## Two-player mode (both human)

    python -m tcpgame server --script scripts/demo/two_player/case1_A.txt
    python -m tcpgame client --script scripts/demo/two_player/case1_B.txt

Case 4 and the full sample run need `--time-limit 3` on the server (the server's value is used by both).

## Expected results

| script | mode | expected final score |
|---|---|---|
| auto/case1_normal | auto | A 0 – 0 B |
| auto/case2_dupack | auto | A 0 – 0 B (bot sends `10 35 100 10` after the 3rd dup) |
| auto/case3_gbn | auto | A 0 – 0 B |
| auto/case4_rwnd | auto | A 0 – -1 B (B timed out after closing the window) |
| auto/case5_error | auto | A 1 – -1 B |
| two_player/case1 | two-player | A 0 – 0 B |
| two_player/case2 | two-player | A 0 – 0 B |
| two_player/case3 | two-player | A 0 – 0 B |
| two_player/case4 | two-player | A 0 – -1 B |
| two_player/case5 | two-player | A 0 – 0 B (B +1, then B -1) |
| two_player/case6 | two-player | A 0 – -1 B (Scenario 2: A +1; Scenario 3: both -1) |
| full_sample_A/B | two-player | A -1 – -1 B |
