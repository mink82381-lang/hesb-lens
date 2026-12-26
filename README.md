# HESB Lens 7.1

Reads receipts, invoices and utility bills on your own computer. Upload a ZIP, check only the doubtful answers, then print one report or download Excel.
Malay item names also get an English name.
Written from scratch. It does not use code or folders from V6 and earlier.

## Start (Windows)

1. Extract the ZIP to a normal folder, for example `C:\HESB-Lens`. Do not put it inside an old HESB Lens folder.
2. Open the Ollama app.
3. Double-click `SETUP.cmd` once. It needs Python 3.12 and the internet.
4. Double-click `CHECK.cmd`. It reads two sample receipts with your real AI, one of them in Malay, and says what works.
5. Double-click `START.cmd`. Your browser opens. Try `samples\samples.zip` and `samples\samples-malay.zip` first.

| File | Use |
|---|---|
| `START.cmd` | Open HESB Lens. Keep its window open while you work. |
| `CHECK.cmd` | Test this computer and the real AI. |
| `EVALUATE.cmd` | Score 30 new labelled receipts, items included, with the real AI. You can close it and open it again to continue. |
| `TEST.cmd` | Run the automated tests (they use a pretend AI). |
| `settings.toml` | Change the model, date order or limits. |
| `data\` | Your documents and answers. Copy this folder to make a backup. |

## What each status means

| Status | Meaning |
|---|---|
| Verified | The image AI's answer is also printed on the page, in the right place. |
| Needs review | There is an answer, but the page does not settle it. The reason is shown. |
| Not found | Nothing was found. |
| Confirmed | You corrected or accepted it. |

The checks do not change an answer, with three exceptions. When a seller or address is almost the same as the print but a part is missing, too much, or misread, the text printed on the page is offered instead, and the answer waits for a person (since 7.6.0). When the AI gives the rounding amount as the tax, the tax is left empty and the reason is shown. A company registration number after the seller, or a company name before the address, is left out. If the AI is off, nothing can be Verified.

| Answer | Verified only when |
|---|---|
| Seller, address | 90% of letters match and every digit is the same. A shop name goes to review when a different SDN BHD name is printed too |
| Date | It is the only document date printed on the page |
| Document and account number | Every character matches |
| Subtotal, tax, bill charges | The exact amount is printed beside its own label |
| Total | The AI and the total rule choose the same amount |
| Item | Name and amount are printed together, quantity x price is right, the name is not only a code, the amount is not zero, and no minus sign was missed |

## English names, groups, summaries and reports

After a document is read, the AI gets a second, separate question with only the item names. It returns an English name and a group for each item, and a category for the document.

- This step cannot change a seller, date or amount. The printed name is always kept beside the English name.
- An English name is dropped when it changes a number, for example 1KG to 2kg. Otherwise nothing can prove a translation, so English names and groups are shown as AI suggestions. You can correct them, and a correction is never overwritten.
- `hesb_lens\malay_words.toml` holds Malay shop words that the model often gets wrong, such as GAM (glue). You can add your own lines.
- If the AI leaves out an item, its list is not used, because every later name could belong to the wrong item. The items are asked again in smaller parts.
- The summary is written by the program from the stored answers. The AI does not write or add up any figure in it.
- **Reports** takes a period and shows totals by month, category, item group and seller. "Open report to print" makes a page for printing or saving as PDF, with every document, what was bought and places to sign. To print a name at the top, add a line such as `organisation = "Finance Department"` near the top of `settings.toml`.
- When printing, choose A4 and untick "Headers and footers". The item groups end with a line for tax, discount, rounding and missing amounts, so they add up to the total.
- The first click on **Approve** lists the answers that nobody has checked yet. A second click approves.
- Documents read by an older version get their English names by themselves the next time you open HESB Lens.

## How it works

upload → `ingest.py` (ZIP, PDF, photo) → `ocr.py` (RapidOCR) → `ai.py` (Qwen through Ollama) → `evidence.py` and `total_check.py` (checks) → `db.py` (SQLite) → `understand.py` (English names, groups, summary) → `web/` (review, reports) → `export.py` (Excel)

- `pipeline.py` joins the steps. `worker.py` reads one document at a time and continues after a restart.
- If the AI returns an empty answer, it is asked once more in a different way. Every call is saved in `data\documents\<number>\reading.json`.
- When you correct the spelling of a seller, the correction is used for the next document from that seller.
- Your documents stay on this computer. The pages open only on this computer, and OpenVINO's usage reporting is switched off.

Correcting itself (7.3): a photo taken sideways or upside down is read again the right way up. When an answer is in doubt, the page is enlarged and read a second time. `repair.py` then compares the readings: an unclear item name is corrected when the printed row and the Malay word list agree, and a common place or company word when both readings of the printed text agree. Digits are never corrected. What the AI first read is shown with every correction. English names come from `malay_words.toml` when the whole name is on it, and stay empty when the AI seems to invent one.

Folders (7.14): make a folder under **Folders**, open it in the menu, and every page then shows only that folder: overview, receipts, reports and Excel. **All folders** shows everything. New receipts go into the folder chosen on the upload page; tick receipts in the list to move them. Deleting a folder keeps its receipts.

Power BI (7.14): **Reports** shows an address (`http://127.0.0.1:8765/power-bi.xlsx`) with all approved receipts, for **Get data > Web** in Power BI Desktop on the same computer. HESB Lens must be open when Power BI refreshes. The Excel file from **Download Excel** works too.

When a person is asked (7.14): only the shop, the date, the total and the items can stop a receipt (`hesb_lens/proof.py`). A doubt about the address, the receipt number, the subtotal or the tax keeps a mark, "Small doubt", also in Excel. A total counts as proven when two independent signs agree: its label, the cash less the change, or the other amounts adding up to it. Doubtful items do not stop a receipt when all items add up to a proven total. Every detail of a utility bill still counts.

Two looks (7.3.1): a small picture is shown to the AI enlarged to 2,000 points, because faint print is easier to read that way. When the seller, date, address or total is still not proven, or the items do not add up, the AI reads the page a second time at another size. Since 7.13 it does not when the AI read what is printed and only the page leaves the question open, for example when day and month could be the other way round. The answer that the printed text proves is kept. When both looks are proven but different, the answer goes to review. When the AI gives a total that is not printed and the page itself proves another one, that one is shown, in review. The second look costs about 6 to 8 seconds, only on doubtful documents. To switch it off, put `second_ai_look = false` in `settings.toml`.

Many receipts at once (7.4): the printed text of the next receipt is read while the AI works on the current one. Every receipt gets its first answers before any receipt gets a second look, and the page updates by itself when the second look is done. The final answers are the same as when each receipt is finished before the next one starts. If a person starts to correct or approve a receipt, the AI does not change it any more. Most of the time goes into the AI writing its answer, so two settings make it write less: `short_answers = true` and `short_second_look = true`. They are off until they are shown to be as accurate (`EVALUATE` has `--short` and `--short-second`). `tools/time_batch.py` times a pile of receipts.

Quicker for one receipt (7.7): the AI starts as soon as the file is open, while the printed text is still being read. If the page turns out to be upside down, the AI is asked again with the upright picture. The page shows the photo at once, then the date and total that the text rules see, then the shop name and the number of items while the AI is still writing. These early answers are only shown, never stored. Shop name and company name (7.9): many receipts print both, for example a shop sign and the registered SDN BHD company. The seller stays the company. A line near the top is shown as the shop name only when it names a kind of shop (KEDAI, PHARMACY, STATIONERY SHOP) or a well-known chain. Other shop names are left blank, and a person can type them. In 7.8 the AI picked the line, but it was right on only 7 of 18 practice receipts, so that version was never installed. A date in the future goes to review, and a receipt with the same seller and receipt number as another one is shown as a possible duplicate. When the app opens, the AI looks at one small trial picture, so the first receipt does not have to wait for its slow start. The seller, date and amounts are not affected.

Photos from the phone (7.10): on "Add receipts", choose "Show the QR code" and scan it with the phone's camera. The laptop and the phone must be on the same Wi-Fi. This opens a second, separate door on port `phone_port` (8766) that can only take in photos and PDF files; it shows no receipts. Its address holds a new secret each time. It closes with the button, after 30 minutes without a photo, or with HESB Lens. The connection is plain HTTP inside your own Wi-Fi, so do not use it on a public network that you do not trust. The first time, Windows may ask whether Python may use the network: choose Allow.

Live test (7.11): other people add receipts that the system has never seen, compare the seller, date, address and total with the paper, and choose Right or Wrong. The page shows how many answers are right, how many mistakes had no warning, and the time for one receipt. The answers are copied when the reading is finished, so a correction or a second reading does not change the score. "Cannot tell" is not counted. After "Finish the test" nothing can be changed, and the result can be printed. Deleting a receipt removes its picture and its answers; only the judgements stay. The judges choose the receipts and make the judgements, so this is not the same as the final test on receipts with known answers.

After reading, "Check doubtful answers one by one" shows one doubtful answer at a time beside its place on the receipt.

Look (7.5): the front page and the working pages use the design supplied by the project owner. `static/ui.css` and `static/landing.css` come from that design, `style.css` and `landing-lens.css` hold what HESB Lens adds, and `icons.svg` holds the icons (Lucide). Fonts and icons are local files, so nothing is loaded from the internet; their licences are in `static/licenses.txt`. The pages may not use inline styles, because the page rule in `web/app.py` blocks them. The moving background stops while receipts are read, because the AI needs the graphics chip.

Speed: when HESB Lens opens it loads the AI and the text reader, so the first document does not wait for them. The AI stays in memory for `ai_keep_minutes` (30) after its last work, and leaves it when HESB Lens closes normally. On a laptop with little memory, set it to 5.

Photos: send the original file from the phone (in WhatsApp choose Document, not Photo). A photo sent the normal way is made much smaller, and faint letters and numbers get lost.

## Measure accuracy

`IMAGES` is a folder of pictures. `LABELS` holds one SROIE-style JSON file for each picture (`company`, `date`, `address`, `total`).

    .venv\Scripts\python -m hesb_lens.evaluate IMAGES LABELS --limit 50
    .venv\Scripts\python -m hesb_lens.evaluate IMAGES LABELS --limit 50 --model numind/nuextract3:q4_k_m

Each run writes `summary.json` and `answers.csv` in `results\`. A stopped run continues when you repeat the command.

For the 350 reserved receipts add `--final`, after everything is frozen. It refuses to score the same files again with changed code, settings or model.

## What was tested, and what was not

Tested on 200 random SROIE **training** receipts (100 to adjust the rules, then 100 fresh ones). No reserved test receipt was used.
These numbers are about the checking rules when they are given the correct answer from the labels. They are **not** the accuracy of the whole system.

| Fresh 100 receipts | Correct answer Verified | Sent to review |
|---|---|---|
| Seller | 97 | 3 |
| Address | 92 | 8 |
| Date | 95 | 5 |
| Total (99 have a label) | 70 | 29 |

On the same 100 receipts the rules were also given wrong answers: 292 values from other receipts (seller, address, date) and 98 totals,
265 values with one changed digit, and 696 other amounts printed on the same receipt. None was Verified.

Not tested yet:

- Most of the app on Windows. It was built and tested on Linux.
- Real invoices and real electricity bills.
- How well the AI translates on real Malay receipts. `tools\try_items.py` scores it on 62 item names written for this test: 37 used to choose the way of asking, 25 written afterwards. The first run on those 25 gave 21 right English names and 25 right groups; the misses were then added to the word list, so a later run is no longer independent.
- Item rows on receipts that were never used to improve the system. Read `receipts-30-items\ABOUT.txt` about the item labels.

## Final test result (25 December 2026)

HESB Lens 7.1.4 with qwen3.5:4b, on a Windows laptop. 337 SROIE test receipts that were kept out of development. The system was frozen first and the test was run once, without stopping (12:47 PM to 1:40 PM).

| Field | Right | Percent | Likely range (95%) | Marked Verified | Verified but wrong |
|---|---|---|---|---|---|
| Seller | 301 of 337 | 89.3% | 85.6 to 92.2% | 320 | 29 |
| Date | 324 of 337 | 96.1% | 93.5 to 97.7% | 312 | 2 |
| Address | 292 of 337 | 86.6% | 82.6 to 89.9% | 297 | 27 |
| Total | 314 of 337 | 93.2% | 90.0 to 95.4% | 235 | 1 |
| All four | 1,231 of 1,348 | 91.3% | | 1,164 | 59 |

Middle time: 8.78 seconds per receipt. The slowest 5% took 14.88 seconds or more.

Version 7.1.5 reads documents in exactly the same way as 7.1.4 (same questions, same picture, same checks). It only starts faster, so this score describes it too.

Version 7.2.0 reads differently, so this score does **not** describe it. It fixes mistakes seen on three phone photos: a misread SDN BHD, a service charge counted as tax, a ticket number taken as the invoice number, and totals that the printed sum proves. `receipts-100-new` holds 100 public receipts that no version had used. The result is under *Comparison of 7.1.5 and 7.2.0*.

How to read it:

- Of the answers marked Verified, 1,105 of 1,164 (94.9%) were right: totals 234 of 235, dates 310 of 312, sellers 291 of 320, addresses 270 of 297.
- "Verified" means that the text was found on the receipt. For sellers and addresses it does not catch every misread letter, or another printed name of the same shop. A person should still look at them.
- 7.6.0 is stricter for sellers and addresses. It was built on known mistakes, so these figures show that the rules work, not how good the app is on new receipts. In saved AI answers for the 50 practice receipts, Verified but wrong went from 9 to 6 of 200 answers (4 of the 6 are SANYU SUPPLY SDN BHD), and no right answer went to review. On 14 real photos, 7 of the 9 known wrong answers now go to review. When the right answers of 174 practice pictures were put in, 10 of 324 went to review.
- 102 totals were sent to a person to check, and 80 of those were right. This is the cost of being careful.

Limits to state with the score:

- An answer counts as right only if it matches the answer key, apart from things like capitals and punctuation. The score was not adjusted for spelling mistakes in the key (for example "BELANGOR" and "INTERANTIONAL").
- 11 of the 29 Verified sellers that were wrong are one shop: the app gives "SANYU SUPPLY SDN BHD", the key says "SANYU STATIONERY SHOP".
- The answer key is an unofficial public copy (github.com/pdrsa/sroie2019). The picture ZIP has 361 files: 3 are copies and 8 are also in the training pictures, which leaves 350 reserved receipts. 13 of those had no key, so 337 were scored.
- These are scanned English and Malaysian receipts. The test does not measure phone photos, energy bills, items, English names, item groups or summaries.
- These receipts are now used. A later version cannot get an independent score from them.

## Comparison of 7.1.5 and 7.2.0 (25 December 2026)

100 public SROIE training receipts that no version had used before (`receipts-100-new`). Each version read them once, on the same laptop with qwen3.5:4b. 7.1.5 reads exactly like 7.1.4.

| Field | 7.1.5 right | 7.2.0 right | 7.1.5 Verified (wrong) | 7.2.0 Verified (wrong) |
|---|---|---|---|---|
| Seller | 84 | 84 | 98 (15) | 98 (15) |
| Date | 97 | 97 | 93 (0) | 93 (0) |
| Address | 88 | 88 | 93 (8) | 93 (8) |
| Total | 86 | 88 | 66 (1) | 72 (1) |
| All four | 355 of 400 | 357 of 400 | 350 (24) | 356 (24) |

- The accuracy is about the same: 7.2.0 corrected 3 totals and lost 1. That is too few to call it more accurate.
- 7.2.0 proves more totals, so a person has fewer to check.
- The other fixes in 7.2.0 (tax without the service charge, invoice number instead of ticket number, a misread SDN BHD) are not scored here. They were seen to work on two phone photos and in the automated tests.
- These receipts are now used. Do not change the system because of them and score it on them again.

## Results with the real AI

Right answers out of 50. `receipts-50` (SROIE training receipts, development only, not a final score), qwen3.5:4b, Windows laptop:

| Version | Seller | Date | Address | Total | Totals Verified | Middle time |
|---|---|---|---|---|---|---|
| 7.0.1 | 41 | 48 | 45 | 38 | 8 | 8.85 s |
| 7.0.2 | 44 | 49 | 44 | 46 | 38 | 8.57 s |

On 30 other training receipts that were never used before (`receipts-30-items`, 7.0.3, same laptop): seller 24, date 30, address 25, total 29 of 30.
Verified but wrong: seller 6, date 0, address 3, total 0. Items: 58 of 66 right, 53 Verified, 4 of them wrong. Middle time 9.66 s.
In 5 of the 6 seller differences the answer is another name printed for the same shop, for example the company instead of the shop name.
7.1.1 sends all 4 of those wrong items to review: 48 items Verified, 0 of them wrong, and the reading scores are the same. Because of that change, these 30 receipts are now development receipts too.

7.0.1 asked for amounts as text. The model left the total blank on 34 of the 50 receipts, so most totals came from the text rule and could not be Verified.
7.0.2 asks for numbers, and asks once more when the total is still blank. These 50 receipts have now been used to improve the system, so they can no longer give an independent score.

## New in 7.15: Ask, Checks and company rules

- **Ask** answers a question about all approved receipts, with a chart and the receipts behind it. Rules read the question first (`asking.py`, `periods.py`). The AI is asked only what an unknown word means. Amounts are added up by ordinary code. When a word stays unclear, no amount is given.
- **Checks** lists receipts that look odd: the same paper twice, a date after the day it was added, or a total 3 times the usual for that shop (`detective.py`). Two photos count as the same paper when they share a printed time and at least 70% of their printed numbers and codes, so receipts without a time are found only by seller, date and total, or by receipt number.
- **Company rules** (`company_rules.py`) belong to one folder or to all receipts. A broken rule is a warning. It never changes an answer or the state of a receipt.
- `python tools/try_questions.py` asks the real AI 46 questions; `--new` and `--last` ask 30 more each; `--words` works without the AI.

## Not in this repository

The receipt pictures and labels used for measuring (`receipts-30-items`, `receipts-50` and the others), the results, and everything in `data\` are left out. `EVALUATE.cmd` needs `receipts-30-items`, so it does not work from a fresh copy. The app, `CHECK.cmd` and `TEST.cmd` do not need them.
