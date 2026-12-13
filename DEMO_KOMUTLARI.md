# Demo Komutları (kişisel not – teslim zip'ine girmez)

## 0. Hazırlık (her terminalde bir kez)

```bash
cd ~/Desktop/network-project
source .venv/bin/activate
```

- Her zaman **önce Terminal 1 (server)**, sonra **Terminal 2 (client)** çalıştırılır.
- Server = **A** (ilk hamleyi yapar), Client = **B**.
- Pencere (GUI) insan oyuncu için otomatik açılır. Öne gelmezse Dock'taki Python ikonuna tıkla.
- "Port meşgul" hatası olursa iki komuta da `--port 5050` ekle.
- Script'li çalıştırmada oyun sonunda pencere açık kalır, sonucu gösterir. İnceleyip kendin kapat.

---

## 1. Testler

```bash
python -m pytest -q
```

Yaklaşık 40 saniye sürer ve tüm demo senaryolarını otomatik oynatıp skorları kontrol eder. Hepsi "passed" olmalı.

---

## 2. Elle oynama

### Bota karşı (sen B, bot A)

```bash
# Terminal 1
python -m tcpgame server --player bot --traps off --pretend off
# Terminal 2
python -m tcpgame client
```

Botun hile yapması için (tuzak paketler ve kayıp numarası) Terminal 1'de şunu kullan:

```bash
python -m tcpgame server --player bot --traps on --pretend on
```

### İki insan (iki pencere)

```bash
python -m tcpgame server    # Terminal 1 – A
python -m tcpgame client    # Terminal 2 – B
```

### Örnek ilk hamleler (bota karşı)

| Kim | Paket (`seq ack rwnd len`) |
|---|---|
| Bot A | `0 0 100 10` |
| Sen B | `0 10 100 20` |
| Bot A | `10 20 100 10` |
| Sen B | `20 20 100 5` |

- **seq:** senin bir sonraki byte'ın.
- **ack:** karşı tarafın son paketindeki seq + len.

### Komutlar (pencere veya terminal)

| Girdi | Anlamı |
|---|---|
| `seq ack rwnd len` | paket gönder (pencerede: kutular + **Send packet** / Enter) |
| `E` | ERROR – karşının son paketi imkânsız |
| `W` | WAIT – sadece usable window ≤ 0 iken |
| `g` | grafiği PNG olarak kaydet / aç |
| `s` / `h` | skor / geçmiş |
| `q` | çık (iki program da kapanır) |

Loglar ve PNG'ler `logs/` klasörüne kaydedilir.

---

## 3. Demo senaryoları – BOT MODU (sen B, bot A)

### Case 1, 2, 3, 5

```bash
# Terminal 1 (bot)
python -m tcpgame server --player bot --traps off --pretend off --seed 1
```

```bash
# Terminal 2 – birini seç
python -m tcpgame client --script scripts/demo/auto/case1_normal.txt   # 1 normal akış
python -m tcpgame client --script scripts/demo/auto/case2_dupack.txt   # 2 üç duplicate ACK
python -m tcpgame client --script scripts/demo/auto/case3_gbn.txt      # 3 Go-Back-N
python -m tcpgame client --script scripts/demo/auto/case5_error.txt    # 5 ERROR yakalama / yanlış ERROR
```

### Case 4 (rwnd = 0 + zaman cezası)

```bash
# Terminal 1
python -m tcpgame server --player bot --traps off --pretend off --seed 1 --bot-len 30 --time-limit 3
# Terminal 2
python -m tcpgame client --script scripts/demo/auto/case4_rwnd.txt
```

### Case 6

Bot modunda oluşamaz, çünkü bot hiçbir zaman hatayı kaçırmaz. Bu senaryo sadece iki oyunculu modda var (gerekçesi: `scripts/demo/auto/case6_note.txt`).

---

## 4. Demo senaryoları – İKİ OYUNCULU MOD

```bash
# Case 1
python -m tcpgame server --script scripts/demo/two_player/case1_A.txt
python -m tcpgame client --script scripts/demo/two_player/case1_B.txt

# Case 2
python -m tcpgame server --script scripts/demo/two_player/case2_A.txt
python -m tcpgame client --script scripts/demo/two_player/case2_B.txt

# Case 3
python -m tcpgame server --script scripts/demo/two_player/case3_A.txt
python -m tcpgame client --script scripts/demo/two_player/case3_B.txt

# Case 4  (server'da --time-limit 3)
python -m tcpgame server --script scripts/demo/two_player/case4_A.txt --time-limit 3
python -m tcpgame client --script scripts/demo/two_player/case4_B.txt

# Case 5
python -m tcpgame server --script scripts/demo/two_player/case5_A.txt
python -m tcpgame client --script scripts/demo/two_player/case5_B.txt

# Case 6
python -m tcpgame server --script scripts/demo/two_player/case6_A.txt
python -m tcpgame client --script scripts/demo/two_player/case6_B.txt
```

### Altı senaryo tek oyunda (full sample)

```bash
python -m tcpgame server --script scripts/demo/full_sample_A.txt --time-limit 3
python -m tcpgame client --script scripts/demo/full_sample_B.txt
```

---

## 5. Beklenen son skorlar

| Senaryo | Bot modu | İki oyunculu |
|---|---|---|
| 1 normal | A 0 – 0 B | A 0 – 0 B |
| 2 dup ACK | A 0 – 0 B (bot 3. dup'tan sonra `10 35 100 10` gönderir) | A 0 – 0 B |
| 3 Go-Back-N | A 0 – 0 B | A 0 – 0 B |
| 4 rwnd = 0 | A 0 – -1 B (pencereyi kapatan B ceza alır) | A 0 – -1 B |
| 5 ERROR | A 1 – -1 B | A 0 – 0 B (B önce +1, sonra yanlış ERROR ile -1) |
| 6 kaçırılan hata | – | A 0 – -1 B (Senaryo 2: A +1; Senaryo 3: ikisi de -1) |
| full sample | – | A -1 – -1 B |

Her script'in içindeki `#` satırları hamlelerin nedenini açıklar. Demoda soru gelirse oradan bakabilirsin.
