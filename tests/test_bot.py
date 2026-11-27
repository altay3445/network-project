"""Bot tests: bot vs scripted human (traps/pretend off) and a randomized bot-vs-bot soak."""

from helpers import P
from tcpgame.bot import Bot
from tcpgame.engine import GameEngine
from tcpgame.protocol import ErrorMsg, Packet, Wait
from tcpgame.validator import Impossible, Valid


def run(human_side, human_moves, bot):
    """Alternate scripted human moves with bot moves (both on one shared engine)."""
    e = GameEngine()
    sent = []
    hm = list(human_moves)
    while hm or e.turn != human_side:
        if e.turn == human_side:
            if not hm:
                break
            mv = hm.pop(0)
        else:
            mv = bot.choose_move(e)
            sent.append(mv)
        e.apply_move(e.turn, mv)
    return e, sent


def test_bot_a_fast_retransmit_and_go_back_n():
    # human = B pretends loss; bot = A must retransmit exactly after the 3rd duplicate ACK
    bot = Bot("A", traps=False, pretend=False, bot_len=10)
    human = [P("0 10 100 20"), P("20 10 100 5"), P("25 10 100 5"), P("30 10 100 5"),
             P("35 20 100 5"), P("40 30 100 5")]
    e, sent = run("B", human, bot)
    assert sent == [P("0 0 100 10"), P("10 20 100 10"), P("20 25 100 10"), P("30 30 100 10"),
                    P("10 35 100 10"),   # fast retransmit right after dup #3
                    P("20 40 100 10"),   # Go-Back-N
                    P("30 45 100 10")]   # Go-Back-N continues
    assert e.score_tuple() == (0, 0) and e.pending is None


def test_bot_catches_impossible():
    bot = Bot("A", traps=False, pretend=False)
    e = GameEngine()
    e.apply_move("A", bot.choose_move(e))
    e.apply_move("B", P("0 15 100 10"))  # B acks unsent bytes
    assert isinstance(bot.choose_move(e), ErrorMsg)
    ev = e.apply_move("A", ErrorMsg())
    assert ev[0].kind == "scenario1" and e.score_tuple() == (1, 0)
    assert e.turn == "B"


def test_bot_never_wrong_error_and_human_wrong_error():
    bot = Bot("A", traps=False, pretend=False)
    e = GameEngine()
    e.apply_move("A", bot.choose_move(e))
    e.apply_move("B", ErrorMsg())  # human's wrong ERROR
    assert e.score_tuple() == (0, -1) and e.turn == "B"
    e.apply_move("B", P("0 10 100 10"))
    for _ in range(20):
        mv = bot.choose_move(e)
        assert not isinstance(mv, ErrorMsg)
        e.apply_move("A", mv)
        s = e.sides["B"]
        e.apply_move("B", Packet(s.snd_next, e.sides["A"].snd_next, 100, 10))
    assert e.score_tuple() == (0, -1)


def test_bot_respects_rwnd_zero_and_waits():
    bot = Bot("A", traps=False, pretend=False, bot_len=95)
    e = GameEngine()
    e.apply_move("A", bot.choose_move(e))           # 0 0 100 95
    e.apply_move("B", P("0 95 5 10"))               # small window (B received 95)
    mv = bot.choose_move(e)
    assert mv == P("95 10 100 5")                  # respects rwnd 5
    e.apply_move("A", mv)
    e.apply_move("B", P("10 100 0 10"))             # rwnd 0
    assert bot.choose_move(e) == Wait()
    e.apply_move("A", Wait())
    e.apply_move("B", P("20 100 30 10"))            # window update
    assert bot.choose_move(e) == P("100 30 100 30")
    assert e.pending is None


def test_bot_traps_are_impossible():
    bot = Bot("A", traps=True, trap_prob=1.0, pretend=False, seed=3)
    for _ in range(30):
        e = GameEngine()
        mv = bot.choose_move(e)
        assert isinstance(mv, Packet) and isinstance(e.check("A", mv), Impossible)


def test_soak_bot_vs_bot_engines_agree():
    a = Bot("A", traps=True, pretend=True, seed=11, bot_len=17, bot_rwnd=60)
    b = Bot("B", traps=True, pretend=True, seed=22, bot_len=9, bot_rwnd=40)
    ea, eb = GameEngine(), GameEngine()   # each program has its own engine
    kinds = set()
    for _ in range(500):
        mover = ea.turn
        bot = a if mover == "A" else b
        mv = bot.choose_move(ea if mover == "A" else eb)
        if isinstance(mv, Packet) and (ea if mover == "A" else eb).pending is None:
            r = (ea if mover == "A" else eb).check(mover, mv)
            kinds.add(type(r).__name__)
        eva = ea.apply_move(mover, mv)
        evb = eb.apply_move(mover, mv)
        assert [x.kind for x in eva] == [x.kind for x in evb]
        assert ea.score_tuple() == eb.score_tuple()
        assert ea.state_hash() == eb.state_hash()
        kinds.update(x.kind for x in eva)
    assert {"Valid", "Impossible", "scenario1"} <= kinds
    assert not any(m.kind == "ERROR" and m.note.startswith("wrong") for m in ea.moves)
