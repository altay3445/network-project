# TCP Game – Claude Code Prompt Paketi

**Kurulum (bir kere):**
1. Boş bir klasör aç (ör. `tcp-game`), `git init` yap.
2. `CLAUDE.md` dosyasını kök dizine koy. Claude Code bu dosyayı her oturumda otomatik okur.
3. Ödev dosyalarını `docs/` altına kopyala (`docs/Project_Document.docx`, `docs/Term_Project.pptx`).
4. Claude Code'u o klasörde başlat ve promptları **sırayla** ver. Her prompt bitince "Kontrol" kısmını
   kendin dene, sorun yoksa commit at (`git commit -am "step N"`).

Toplam 8 prompt var: 1–7 demoya hazır sürümü çıkarır, 8 raporu yazar.
Her adımdan sonra genelde 1–2 küçük düzeltme promptu gerekir (en altta şablonu var).

---

## Prompt 1 – İskelet, bağlantı, sıra yönetimi
```
Read CLAUDE.md fully. Then set up the project skeleton exactly as in the "Layout" section
(pyproject or requirements.txt with matplotlib and pytest).

In this step implement ONLY the transport and turn-taking, with no TCP validation and no scoring yet:
- protocol.py: message dataclasses + newline-delimited JSON encode/decode for all message types in
  "Wire protocol".
- net.py: server (listens) and client (connects), a reader thread that pushes decoded messages into a queue.
- cli.py: human input that does not block the network (stdin reader thread + queue), parsing of
  "seq ack rwnd len", E, W, g, s, h, q. Invalid syntax is rejected locally with a hint (this is not an ERROR).
- __main__.py: the CLI from the "CLI" section (unused options can be accepted and ignored for now).
- A minimal engine.py that only enforces the turn order (A first, then alternating) and keeps a move list.
- HELLO exchange at start, QUIT ends both programs cleanly.
- --script FILE support for human input.
Add tests for message encoding/decoding and the turn order. Show me the exact commands to run the
server and the client in two terminals.
```
**Kontrol:** İki terminalde server ve client'ı aç, birkaç paket gönder. Sıra kuralına uyuluyor mu, `q` ikisini de kapatıyor mu?

---

## Prompt 2 – TCP durumu ve validator (en kritik adım)
```
Implement state.py and validator.py exactly as specified in CLAUDE.md sections
"Per-side state", "Validity checks" and "Applying a packet". Pure functions/classes only, no I/O.
- validate(packet, sender_state, receiver_state) -> Valid | Impossible(check_number, reason_text).
  reason_text must be human readable, e.g. "rwnd 50 < 80: A's rwnd was 100 and it received 20 bytes".
- Each check gets a comment with its TCP reasoning.
Write thorough pytest tests:
- the 11-packet worked example in CLAUDE.md: every packet valid, and the state after each packet
  (snd_base, snd_next, rcv_next, ack_count, fast_retx_pending) is what we expect;
- all listed impossible variants (too-early retransmission, too-late retransmission, rwnd example);
- ack going backwards, ack for unsent bytes, ack covering out-of-order data, seq gap,
  length 0, window overflow, valid 1-byte probe when the usable window is 0, pretending loss is valid.
Do not wire it into the game yet. Print a table summarising which test covers which rule.
```
**Kontrol:** `pytest -q` tamamen yeşil olmalı. Rapor ve demo için validator'ı satır satır anlaman lazım, Claude'a "explain validator.py check by check" diye sorabilirsin.

---

## Prompt 3 – Engine: gizli kontrol, senaryolar, skor, rollback
```
Implement the full GameEngine in engine.py following "Scenarios and scoring" and "Score agreement"
in CLAUDE.md, and wire it into the game loop for two-player mode.
- Every move (PKT / ERROR / WAIT / TIMEOUT) goes through engine.apply_move(side, move); both programs
  call it for their own and the peer's moves, so both engines see the same ordered move list.
- Hidden validation: the engine records the first impossible packet as the pending error but the UI
  shows nothing about validity until a scenario is resolved.
- Scenario 1, 2, 3, wrong ERROR: scoring, snapshot/rollback to the state before the impossible packet,
  moves marked cancelled, turn handed to the offender (or stays with the wrong-ERROR sender).
- On resolution both programs print: scenario, which packet was impossible and why, new score.
- SYNC message with score + state hash after each score change; mismatch -> loud warning.
Tests: scenario 1, 2, 3 and wrong ERROR, each in both directions (A offender and B offender),
including that play correctly continues from the restored state after the rollback.
```
**Kontrol:** İki terminalde slayttaki örneği dene: `A:0 0 100 10`, `B:0 10 100 20`, `A:10 20 50 10`, ardından B `E` → B +1 almalı ve A tekrar göndermeli. Sonra yanlış ERROR'u dene.

---

## Prompt 4 – Süre limiti, WAIT, rwnd = 0
```
Implement Rule 3 and the rwnd = 0 policy exactly as in "Time limit and rwnd = 0" in CLAUDE.md:
- per-turn timer with --time-limit (default 60), server's value shared via HELLO;
- TIMEOUT message, -1 to the side that must send, its turn continues, timer restarts;
- WAIT move only when usable_window <= 0; auto-WAIT without penalty; the "both stuck -> probe required,
  timeout penalized" exception; 1-byte window probe handling.
- Show the remaining time in the prompt (e.g. "[A] your move (42s) >").
Tests (use a fake clock, not real sleeps): normal timeout penalty, B advertises rwnd=0 -> A WAITs
without penalty -> B times out and is penalized, small rwnd respected, both-stuck probe case.
Then explain in 5-6 sentences, for the report, why the penalty goes to the side that advertised rwnd=0.
```
**Kontrol:** `--time-limit 10` ile dene. B `rwnd=0` göndersin, A'nın beklediğini ve cezanın B'ye yazıldığını gör.

---

## Prompt 5 – Auto mode (bot)
```
Implement bot.py following "Auto mode (bot)" in CLAUDE.md and hook it in via --player bot,
with --traps, --pretend, --trap-prob, --pretend-prob, --bot-len, --bot-rwnd, --seed.
- The bot uses its own engine to always know the truth, catches every impossible packet,
  never sends a wrong ERROR, handles fast retransmit, Go-Back-N, small windows, rwnd=0, WAIT and probes.
- Trap packets are generated by mutating one field of a valid packet and are verified impossible by the validator.
- Add a small delay (0.5 s) before the bot moves so a human can follow; print the bot's moves like a human's.
Tests: bot vs scripted human with traps/pretend off for: the 11-packet example (human = B pretends
loss, bot = A must retransmit exactly after the 3rd duplicate ACK and then Go-Back-N), human sends an
impossible packet -> bot ERRORs, human sends wrong ERROR -> human -1, human advertises rwnd 0.
Also a randomized soak test: bot vs bot with traps/pretend on for 500 moves with a fixed seed,
asserting both engines always agree on score and state hash.
```
**Kontrol:** `server --player bot --traps off --pretend off` ve `client` (human) ile kısa bir oyun oyna. Sonra trap'ler açıkken bir oyun daha oyna.

---

## Prompt 6 – Timeline grafiği ve loglama
```
Implement timeline.py and logger.py as described in "Timeline graph" in CLAUDE.md.
- The graph must look like the lecture segment diagrams: two vertical timelines, slanted arrows, labels.
- Styles for normal / retransmission / ERROR / WAIT / cancelled / impossible / timeout / score change.
- 'g' during the game saves and opens the current PNG (use a non-blocking approach that works on
  Windows and macOS); on quit save PNG + JSON log + readable text log in --log-dir.
- Make the graph readable for 40+ moves (auto figure height, small fonts, numbered moves).
Generate a sample graph from the 11-packet example plus one scenario-1 error and show me the file path.
```
**Kontrol:** PNG'yi aç. Derslerdeki diyagrama benziyor mu, iptal edilen paketler belli oluyor mu? Bu kısım puanın önemli bir parçası, beğenmediğin her şeyi düzelttir.

---

## Prompt 7 – Demo senaryoları, e2e testler, README, teslim paketi
```
Prepare everything for the demo:
1. scripts/demo/: input scripts covering all six graded cases (see CLAUDE.md) for
   (a) auto mode: human scripts only, bot with --traps off --pretend off --seed 1;
   (b) two-player mode: one script per side. Case 6 must cover both scenario 2 and scenario 3.
   Add a comment line before each case explaining what is tested and the expected score change.
2. tests/test_e2e.py: start server and client as real subprocesses on a free port with these scripts
   and assert the final scores and key log lines. Must pass on Windows, macOS and Linux.
3. One "full sample run" covering all six cases in one game (for the report): run it and save the log + timeline PNG to docs/sample_run/.
4. README.md: requirements, install, how to run each mode, all options, controls, how to run tests,
   design summary.
5. A make_submission.py that creates the source zip (code + README + scripts, no venv/caches/logs).
Then run the whole test suite and the full sample run, and list anything that still looks wrong.
```
**Kontrol:** Demo provası yap. Bir arkadaşın hoca gibi paketleri dikte etsin, sen elle gir. Hem auto hem two-player modunda dene.

---

## Prompt 8 – Rapor
```
Write the project report in docs/report.md (and export it to docs/report.pdf, e.g. with pandoc or
a small script using matplotlib/reportlab), based ONLY on what the code actually does. Sections required by the assignment:
1 Introduction & Architecture (design, how the two programs connect, how to run)
2 Message Format (exact JSON of every message)
3 Validity Rules (complete list, each with its TCP reasoning; reference validator.py)
4 rwnd = 0 (what we do, who is penalized, why)
5 Scoring (how points are decided, how both sides stay in agreement)
6 Auto Mode (how the bot builds packets and detects errors)
7 Sample Run (log excerpt + timeline graph from docs/sample_run covering all six cases)
8 Member Contributions (leave a table with placeholders for names and tasks)
Keep it clear and concise (about 8-12 pages with figures). Where the assignment left a decision to us,
say explicitly that it is our design decision and justify it.
```

---

## Düzeltme promptu şablonu (her adımdan sonra gerekirse)
```
Bug: <ne yaptım – tam girdiler>
Expected: <ne olmalıydı, CLAUDE.md'deki hangi kurala göre>
Actual: <ne oldu – terminal çıktısını yapıştır>
Fix it, add a regression test, and run pytest.
```

## Demo hazırlığı (isteğe bağlı, son gün)
```
Act as the instructor of a Computer Networks course. Ask me 15 conceptual questions about
this project's TCP mechanisms (GBN, fast retransmit, cumulative ACK, flow control, rwnd=0, persist
timer) and about our code, one at a time, and correct my answers.
```
