# Design: terms of use and questionnaire before the QR code

> Status: v3, 2026-12-10, after the second review (decisions in §10).
> Implemented 2026-12-10, phases 1-4 (`sw/kiosk/`); see §11 for running it.
> Still to do by hand: a dry run on the touch screen with a `kill -9`
> mid-survey, and the 7-day lifecycle rule on the R2 bucket. Branch: `feature/terms-of-use-and-questionnarie`.
>
> Goal: at the next event (about 1000 customers over 3 days), every customer
> agrees to the terms of use, answers a short questionnaire, and then gets the
> QR code. Every answer is stored **durably**: the survey data is the most
> valuable output of the event, and must survive a crash of the app, the
> cameras or the robot. All screens are in Korean, with a
> button to switch to English.

---

## 1. How it works today

`sw/livestream.py` is a single operator window. The operator presses
**Start**, the robot plays the motion while the FPV camera records, and the
clip is downloaded. As soon as the download finishes, `done()` in
`_download_take` computes the public URL from the bucket key, writes the QR
PNG and opens `_open_qr_window`, a small `Toplevel` on the operator's screen.
The post-processor then watermarks/renders the clip and uploads it to
Cloudflare R2. On startup, `sync_uploads` uploads every `_watermarked.mp4` of
the folder that is missing from the bucket.

So today the customer only sees the QR code, nothing records whether they
agreed to anything, and every clip is uploaded.

## 2. What changes, in short

1. A new **customer screen**: an ordinary window (title bar, movable,
   resizable), laid out for the 1280×800 touch screen but never pinned to a
   monitor. Like the old QR window, it opens only when the recording stops
   and hides when the session ends, reopening where the operator left it.
   It walks the customer through
   **Terms → Questionnaire → QR**, with big touch buttons and a language button
   (`English` / `한국어`) in the top-right corner. Every session starts in
   Korean.
2. **Consent gates the upload.** A clip is uploaded, and its QR code shown,
   only after the customer accepts the required terms. If they decline, the
   clip is kept on the laptop only, is never uploaded (also not by
   `sync_uploads`), and they can still answer the questionnaire.
3. **Durable data**: every tap is appended to a local journal file and
   flushed to disk immediately (§6). The survey works even when the cameras or
   the robot fail.
4. The operator window gets a "Customer screen" status line and three buttons:
   **New customer** (a survey-only session, e.g. when the camera failed),
   **Reset screen** and **Show QR again**. It also shows a red warning
   whenever a data write fails.
5. A `kiosk` block in `livestream_config.json` turns the feature on or off and
   places the window. With it off, the app behaves exactly as today.

## 3. The sequence

```
 operator:          Start ─▶ recording ─▶ stop ─▶ download ─▶ URL known ─▶ (upload once consent is given)
 customer screen:   WELCOME ─▶ RECORDING ─▶ TERMS ─┬─ agree ──▶ SURVEY ─▶ CONTACT ─▶ (WAIT) ─▶ QR ─▶ THANKS ─▶ WELCOME
                                                 └─ decline ─▶ DECLINED ─▶ SURVEY ─▶ CONTACT ─▶ THANKS ─▶ WELCOME
```

- **WELCOME** and **RECORDING**: the window is hidden. When the operator
  presses Start, a session opens for the take, with nothing on screen.
- **TERMS**: the window opens as soon as the recording stops (§4).
- **DECLINED**: "영상은 업로드되지 않으며, QR 코드가 제공되지 않아요" (the video
  will not be uploaded and no QR code is given), with **돌아가기** (back to the
  terms) and **설문만 참여하기** (answer the questions anyway).
- **SURVEY** and **CONTACT**: §5. The download and render take tens of
  seconds, so the questionnaire fills time the customer would spend waiting.
- **WAIT**: only if the survey is done before the URL is known:
  "영상을 준비하고 있어요…".
- **QR**: big QR code, "휴대폰 카메라로 QR을 스캔하세요. 링크는 7일 동안 유효해요"
  (scan with your phone camera; the link works for 7 days). Ends with **완료**
  (done), the operator's Reset, or after 90 s.
- **THANKS**: 3 s "감사합니다! @selkabot 을 팔로우해 주세요", then the window
  hides.
- The window's **close button** ends the session: on QR, WAIT or NO_VIDEO it
  counts as completed; earlier, as `abandoned:window_closed` (no consent, so
  no upload).

There is only one customer at a time. If the operator presses Start while a
session is still open on the customer screen, that session is closed as
`abandoned` (answers so far are kept) and the new one begins.

### 3.1 Skips, timeouts and failures

- Each question has a small **건너뛰기** (skip) link. Skipped answers are
  stored as `null`, so the completion rate is measurable.
- 60 s without a touch in TERMS, SURVEY or CONTACT closes the session as
  `abandoned`. Answers given so far are already saved (§6). An abandoned
  session that never accepted the terms counts as **no consent**: its clip is
  not uploaded.
- If the recording or download fails, the session still goes through TERMS
  and the survey; it just has no QR, and the screen says so. The operator's
  **New customer** button starts a session with no take at all.

## 4. Terms of use

One scrollable page. Each item has a one-line summary, a **자세히 보기**
(details) toggle with the full text below, and its own checkbox.
**모두 동의합니다** (agree to all) ticks everything; **동의하고 계속** (agree
and continue) is enabled once the required items are ticked; **동의하지 않음**
(decline) goes to DECLINED. The English page is a direct translation, with
the company named Robojob Co., Ltd.

> ⚠️ This is a draft, not legal advice. Have it checked by someone who knows
> PIPA before the event if at all possible.

**촬영 영상 및 개인정보 이용 약관** — 주식회사 로보잡 · 약관 버전 2026-12-v1

**[필수] 1. 영상 촬영 및 개인정보 수집·이용 동의**
- 수집 항목: 로봇 카메라와 삼각대 카메라로 촬영된 영상(얼굴 등 외모, 음성 포함), 촬영 일시
- 이용 목적: 영상 편집 및 QR 코드를 통한 다운로드 제공
- 보유 기간: 다운로드 서버에서는 업로드 후 7일이 지나면 자동 삭제됩니다. 촬영 장비의 원본은 7일 이내에 삭제됩니다. 단, 3번에 동의하신 경우 동의를 철회하실 때까지 보관합니다.
- 동의를 거부하실 수 있습니다. 거부하시면 영상은 업로드되지 않고 QR 코드가 제공되지 않으며, 원본은 위 기간 내에 삭제됩니다.

**[필수] 2. 개인정보 국외 이전 및 처리 위탁 동의**
- 이전받는 자: Cloudflare, Inc. (영상 저장·다운로드 서버, Cloudflare R2), 연락처 privacy@cloudflare.com
- 이전 국가: 미국 등 Cloudflare 데이터센터 소재 국가
- 이전 일시·방법: 촬영 직후 인터넷(암호화 전송)을 통해 전송
- 이전 항목: 편집된 촬영 영상
- 보유 기간: 업로드 후 7일
- QR 코드의 다운로드 링크는 링크를 가진 누구나 열 수 있으니 공유에 유의해 주세요.
- 거부하시면 QR 다운로드를 이용하실 수 없습니다.

**[필수] 3. 만 14세 이상 확인**
- 만 14세 이상이거나, 법정대리인(보호자)이 함께 있으며 동의합니다.

**[선택] 4. 영상의 SNS 및 홍보 활용 동의**
- 이용 목적: 주식회사 로보잡 공식 SNS(인스타그램·페이스북 @selkabot, 틱톡, 유튜브 등) 게시, 홍보물 및 사업·투자 소개 자료
- 이용 항목: 편집된 촬영 영상 (이름 등 다른 정보는 함께 공개하지 않습니다)
- 보유 기간: 동의 철회 시까지. 요청하시면 지체 없이 게시물을 내리고 영상을 삭제합니다.
- 동의하지 않으셔도 영상 다운로드에는 아무런 영향이 없습니다.

**[선택] 5. 연락처(이메일 또는 인스타그램) 수집·이용 동의**
- 수집 항목: 이메일 주소 또는 인스타그램 계정 (설문 마지막에 직접 입력하신 경우에만)
- 이용 목적: 이벤트·신규 서비스 소식 안내, 설문 관련 문의, 도입 상담 연락
- 보유 기간: 수집일로부터 1년 또는 동의 철회 시까지
- 동의하지 않으셔도 서비스 이용에 영향이 없습니다.

**설문 응답 안내** (no checkbox)
- 설문 응답은 서비스 개선과 통계·사업 분석에 사용되며, 투자자·협력사에는 개인을 알아볼 수 없는 통계 형태로만 제공됩니다.

**이용자의 권리**
- 언제든지 개인정보의 열람·정정·삭제·처리정지와 동의 철회를 요청하실 수 있습니다. 요청 시 촬영 일시를 알려 주시면 빠르게 찾아 처리해 드립니다.

**촬영 및 안전 안내**
- 촬영 중에는 표시된 위치에 서 계시고, 로봇에 손을 대거나 가까이 다가가지 마세요. 현장 직원의 안내를 따라 주세요.
- 다운로드한 영상은 개인적 용도로 자유롭게 이용하실 수 있습니다. 영상에 함께 찍힌 다른 사람의 초상권을 존중해 주세요.

**개인정보 보호책임자 및 문의**
- 주식회사 로보잡 · 이메일 hello@selkabot.com · 인스타그램/페이스북 @selkabot

What each part is for: items 1–3 are what PIPA requires to film and upload
(collection/use, overseas transfer, age 14). Items 4 and 5 are optional by
law: marketing use and contact details may not be made a condition of the
service. The survey note covers sharing statistics with investors. The rights
section and the privacy officer contact are mandatory disclosures. The safety
paragraph matters because the customer stands next to a moving robot.

Stored with each consent: every checkbox, the terms version, the language, and
the time it was accepted.

## 5. Questionnaire

One question per screen, answers as big buttons, a progress bar ("2 / 6").
Tapping an answer goes to the next question at once. A **이전** (back) button
lets the customer change an answer.

| # | Id | Korean | English | Answers |
|---|---|---|---|---|
| 1 | `fair_price_krw` | 이 영상 한 편, 얼마가 적당하다고 생각하세요? | What's a fair price for this video? | 1,000원 · 5,000원 · 10,000원 · 15,000원 · 20,000원 이상 · 기타 |
| 2 | `visit_robot_studio` | 이런 로봇이 있는 셀프 사진관에 가 보시겠어요? | Would you visit a photo studio with a robot like this? | 네 · 아니요 |
| 3 | `liked` | 오늘 체험, 마음에 드셨나요? | Did you like it? | 네 · 아니요 |
| 4 | `age_group` | 연령대를 알려 주세요 | Your age group | 10대 미만 · 10대 · 20대 · 30대 · 40대 · 50대 이상 |
| 5 | `business_interest` | 매장이나 행사를 운영하시나요? 이 로봇 도입에 관심 있으세요? | Do you run a shop or events and want this robot? | 네 · 아니요 |
| 6 | `contact` | 소식을 받아 보시겠어요? 이메일 또는 인스타그램 (선택) | Want to hear from us? Email or Instagram (optional) | text box |

- **기타** (other) opens an on-screen number keypad (원). Stored as an
  integer, e.g. `fair_price_krw: 7000`; "20,000원 이상" is stored as `20000`
  with `fair_price_plus: true`.
- **Contact** shows an on-screen keyboard with Latin letters, digits and
  `@ . _ -`. Emails and Instagram handles never need Korean, which also avoids
  Tk's unreliable Korean input on Linux. A toggle chooses **이메일** or
  **인스타그램** (the latter shows a fixed `@` prefix). The value is checked
  loosely (an email needs `@` and a dot; a handle is 1–30 of `a-z 0-9 . _`).
  If consent item 5 wasn't ticked on the terms page, this screen shows the
  same consent line with a checkbox, and **저장** (save) stays disabled until it
  is ticked. **건너뛰기** (skip) is prominent: this field is optional.
- The questions live in `sw/kiosk/questions.py` as data, so a question can be
  changed between event days without touching the UI code.

### 5.1 Data collected automatically

Each session also records: session start, recording start/stop, terms shown
and answered, QR shown, time spent on each screen, language, outcome
(`completed`, `declined`, `abandoned`), the motion, the take stamp and the clip
keys. From these the report gives throughput (customers/hour), time per
customer, consent rate, SNS opt-in rate, contact opt-in rate and survey
completion rate.

## 6. Durable data storage

### 6.1 Journal (on the laptop)

- One append-only file per day: `<data_dir>/journal/2026-12-11.jsonl`, with
  `data_dir` defaulting to `~/selkabot_data/kiosk`. It's outside the repo and
  the video folders, so a `git clean`, a folder rename or deleted videos don't
  touch it.
- **Every event is one JSON line**, written as it happens: session opened, the
  terms answer, each answer, language switch, contact saved, QR shown, outcome.
  After each line the file is `flush()`ed and `os.fsync()`ed, so a crash, power
  cut or killed app loses at most the tap being written. A reader skips a torn
  last line.
- Each line carries the session id, the take stamp (if any), a sequence number
  and the wall-clock time, so a session can be rebuilt from its lines alone.
  When a session ends, a `session_closed` line with the full record is
  appended, so the common case needs no rebuilding.
- The journal is only ever appended to, never rewritten. File mode 600,
  because it holds email addresses.
- The writer is its own small class with no imports from the camera, robot or
  upload code, and it runs in the Tk thread (a few microseconds per line, plus
  the fsync). A failed write is retried once, then shown as a red banner in
  the operator window; the line is kept in memory and written with the next
  event.
- Copying `~/selkabot_data/kiosk` somewhere else at the end of each day is a
  manual step. An off-site backup to a private bucket can be added later.

### 6.2 Consent file per take (for the upload gate)

Separate from the journal: `<clip_dir>/<stamp>_consent.json`, written
atomically (temp file + rename) **before the shutter starts**, with
`"status": "pending"`. It's rewritten to `accepted` or `declined` when the
customer answers.

- The post-processor watermarks/renders as today. Before uploading it checks
  this file: `accepted` → upload; `pending` → hold the clip until the
  customer answers (the Tk thread resubmits it then); `declined` or
  abandoned → keep it local only.
- `sync_uploads` skips any clip whose take has a consent file that isn't
  `accepted`. Takes without a consent file (from before this feature, or with
  the kiosk turned off) are uploaded as today. Because the file is written
  before recording starts, a crash at any point never leads to an upload
  without consent.

### 6.3 Example

Journal lines:

```json
{"seq": 1, "t": "2026-12-11T14:30:05.120+09:00", "session": "s_20261211_143005", "stamp": "20261211_143005", "ev": "session_opened", "motion": "updownup_land"}
{"seq": 2, "t": "...", "session": "s_20261211_143005", "ev": "terms_answered", "terms_version": "2026-12-v1", "language": "ko", "consent": {"recording": true, "overseas_transfer": true, "age_14": true, "sns": false, "contact": true}}
{"seq": 3, "t": "...", "session": "s_20261211_143005", "ev": "answer", "q": "fair_price_krw", "value": 5000}
{"seq": 9, "t": "...", "session": "s_20261211_143005", "ev": "session_closed", "outcome": "completed", "record": {"...": "the full session"}}
```

Report: `uv run python -m sw.kiosk.report [--data-dir ...]` reads every journal
and writes `survey.csv`, one row per session, with contacts in a separate
`contacts.csv` so the main file can be shared. It also prints counts per
answer, consent rates, and throughput per hour and per day.

## 7. Video retention (7 days)

- **R2**: set a lifecycle rule on the video bucket in the Cloudflare dashboard
  that deletes objects 7 days after upload (a one-time manual step).
- **Laptop**: deleting local originals is handled by hand by the operator.

## 8. Code structure

Following the existing pattern (`sw/robot/ui_state.py`, `sw/camera/tpv_state.py`):
pure logic that is fully unit-tested, and a thin Tk layer.

| File | Role |
|---|---|
| `sw/kiosk/strings.py` | Every on-screen text as `{"ko": ..., "en": ...}`, the terms text, `TERMS_VERSION` |
| `sw/kiosk/questions.py` | The questions as data: id, text key, options, kind (buttons, keypad, contact) |
| `sw/kiosk/state.py` | Pure state machine `transition(state, event) -> (state, actions)`. States WELCOME, RECORDING, TERMS, DECLINED, SURVEY, CONTACT, WAIT, QR, THANKS |
| `sw/kiosk/journal.py` | Append + fsync journal, torn-line-tolerant reader, session rebuild |
| `sw/kiosk/consent.py` | Per-take consent file: atomic write, read, `upload_allowed(clip)` |
| `sw/kiosk/window.py` | Full-screen Tk `Toplevel` on the touch screen; on-screen keypad and keyboard; NanumSquareRound font |
| `sw/kiosk/report.py` | CSV export and summary |
| `sw/livestream.py` | Opens a session at Start (consent file before the shutter), feeds recording/URL events, holds uploads until consent, replaces `_open_qr_window` with the customer QR screen, operator buttons and warnings |
| `sw/sync_uploads.py` | Skips clips without accepted consent |

Config (`livestream_config.json`):

```json
"kiosk": {"enabled": true, "data_dir": "~/selkabot_data/kiosk",
          "qr_timeout_s": 90, "idle_timeout_s": 60}
```

## 9. Implementation phases (one commit each, tests green)

1. **Data layer first**, because it's the most valuable part: `journal`
   (fsync, torn-line reader, rebuild) and `consent`, with tests that cut the
   file mid-line and check that nothing before it is lost.
2. **Pure core**: `strings`, `questions`, `state` with tests for every
   state/event pair, timeouts, decline and abandon paths, and a ko/en
   completeness check for every string.
3. **Customer window + app integration**: the Tk window, keypad and keyboard,
   the `livestream.py` wiring, the upload gate, the `sync_uploads` skip, the
   operator buttons, and a Tk smoke test. Then a dry run by hand on the touch
   screen: one accepted, one declined and one abandoned session, and a
   `kill -9` of the app mid-survey to check the journal.
4. **Report** script with a test.

## 10. Decisions

Review of 2026-12-10 (first round):
- Order: terms **after** recording.
- The 1280×800 display is the customers' touch screen.
- Questions: the three original ones plus age group, business interest and an
  optional email/Instagram box. No "무료일 때만" price button.
- Videos stay 7 days. Company: 주식회사 로보잡 (Robojob Co., Ltd.). Contact
  hello@selkabot.com, Instagram and Facebook @selkabot.
- Declined customers: record, but don't upload.
- The contact consent is on the terms page and repeated on the contact screen.
- All data must be saved permanently and survive app, camera or robot
  failures (§6).

Second round:
- The contact box is the same whatever the business-interest answer.
- One customer at a time: no session queue.
- Keep "20,000원 이상".
- Local originals are deleted by hand; no retention scripts.
- Data stays local for now: no backup bucket, no USB mirror.

## 11. Running it at the event

- Start the app as usual: `uv run python -m sw.livestream`. With the `kiosk`
  block in `sw/livestream_config.json`, the customer window opens after each
  recording; drag it to the touch screen (or anywhere) once and it reopens
  there. `--no-kiosk` brings back the old QR window.
- If touches land on the wrong monitor, map the touch screen to its output
  once per boot: `xinput list` to find it, then
  `xinput map-to-output "<touch device name>" DP-1-0`.
- The operator row shows the customer screen's state, and **New customer**
  (survey without a recording), **Reset screen** and **Show QR again**. A
  red banner means survey data or a consent file could not be written: fix
  it (disk full, permissions) before the next customer.
- Survey data: `~/selkabot_data/kiosk/journal/YYYY-MM-DD.jsonl`. Copy that
  folder somewhere else at the end of each day.
- Report: `uv run python -m sw.kiosk.report` writes `survey.csv` and
  `contacts.csv` to `~/selkabot_data/kiosk/report/` and prints the summary.
  `survey.csv` has no contact details and can be shared; `contacts.csv`
  cannot.
- Declined or abandoned takes stay in the video folder with a
  `<stamp>_consent.json` that says so; neither the app nor `sync_uploads`
  uploads them.
