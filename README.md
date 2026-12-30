# HESB Lens 7.27

Reads receipts, invoices and utility bills on your own computer. Upload a ZIP, check only the doubtful answers, then print one report or download Excel.
Malay item names also get an English name.
Written from scratch. It does not use code or folders from V6 and earlier.

## Install (Windows)

Download the setup file from https://mink82381-lang.github.io/hesb-lens/ . It installs HESB Lens with its own Python, Ollama and the AI, and then tests them. `installer/` holds its source.

## Start from the source code (Windows)

1. Extract the ZIP to a normal folder, for example `C:\HESB-Lens`. Do not put it inside an old HESB Lens folder.
2. Open the Ollama app.
3. Double-click `SETUP.cmd` once. It needs Python 3.12 and the internet.
4. Double-click `CHECK.cmd`. It reads two sample receipts with your real AI, one of them in Malay, and says what works.
5. Double-click `START.cmd`. HESB Lens opens in its own window. Try `samples\samples.zip` and `samples\samples-malay.zip` first.

| File | Use |
|---|---|
| `START.cmd` | Open HESB Lens in its own window. Closing the window stops it. |
| `CHECK.cmd` | Test this computer and the real AI. |
| `EVALUATE.cmd` | Score 30 new labelled receipts, items included, with the real AI. You can close it and open it again to continue. |
| `FASTER-AI.cmd` | Optional: download a faster build of the same AI once (about 3.5 GB). |
| `TEST.cmd` | Run the automated tests (they use a pretend AI). |
| `settings.toml` | Change the model, date order or limits. |
| `data\` | Your documents and answers. The page **Backup** copies them to a second place by itself. |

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

Fewer marks (7.16): a small doubt that the other numbers answer loses its mark: tax and subtotal that add up to the total, items that together add up to a proven total, and a shop name corrected from the print. Amounts that stand beside the wrong item names always stop a receipt, although their sum is right (`evidence.shifted`).

Faster AI (7.16): `FASTER-AI.cmd` downloads another build of the same Qwen3.5 4B once (about 3.5 GB) and sets it up like the usual one. It guesses several word pieces ahead and keeps only the right ones. HESB Lens uses it by itself when it is installed, and the usual model when it is not. On 64 practice receipts, with the program of 7.15.1, the median reading took 8.3 seconds instead of 11.9, and 241 of 255 answers were right with both. To go back, put `fast_model = ""` in `settings.toml`. Two more corrections come from the printed text: a fuel brand alone (PETRONAS) gives way to the printed name of the station, and an item that has only the shop's code gets the name printed below it.

Better proof of totals (7.23): when the printed lines below a subtotal (discount, service charge, tax, rounding) add up to the total, that total is Verified. When the cash less the change says another amount than the answer, a person is asked. A receipt with a Singapore address or S$ and no RM gets the currency SGD, also when the AI says MYR. These rules were made from 24 public phone photos (8 of them needed a person before for a right total), so their result on those photos is no fair score. Bills of Sabah Electricity and Sarawak Energy: the billing period can be proven by the meter row, and "Balance Carried Forward" is known. Only 3 old, partly covered pictures of them were available.

Quicker bills (7.19): the pages after the first page of a bill are only asked for the details, and not at all when the print already proves every detail. The slow second reading of a photo's print is done only when an important answer is still open after the sums of the bill. The maximum demand comes from the meter row in kW whenever that row proves it, also when the AI read another number. The charge lines of later pages are no longer listed as items.

Two looks (7.3.1): a small picture is shown to the AI enlarged to 2,000 points, because faint print is easier to read that way. When the seller, date, address or total is still not proven, or the items do not add up, the AI reads the page a second time at another size. Since 7.13 it does not when the AI read what is printed and only the page leaves the question open, for example when day and month could be the other way round. The answer that the printed text proves is kept. When both looks are proven but different, the answer goes to review. When the AI gives a total that is not printed and the page itself proves another one, that one is shown, in review. The second look costs about 6 to 8 seconds, only on doubtful documents. To switch it off, put `second_ai_look = false` in `settings.toml`.

Many receipts at once (7.4): the printed text of the next receipt is read while the AI works on the current one. Every receipt gets its first answers before any receipt gets a second look, and the page updates by itself when the second look is done. The final answers are the same as when each receipt is finished before the next one starts. If a person starts to correct or approve a receipt, the AI does not change it any more. Most of the time goes into the AI writing its answer, so two settings make it write less: `short_answers = true` and `short_second_look = true`. They are off until they are shown to be as accurate (`EVALUATE` has `--short` and `--short-second`). `tools/time_batch.py` times a pile of receipts.

Quicker for one receipt (7.7): the AI starts as soon as the file is open, while the printed text is still being read. If the page turns out to be upside down, the AI is asked again with the upright picture. The page shows the photo at once, then the date and total that the text rules see, then the shop name and the number of items while the AI is still writing. These early answers are only shown, never stored. Shop name and company name (7.9): many receipts print both, for example a shop sign and the registered SDN BHD company. The seller stays the company. A line near the top is shown as the shop name only when it names a kind of shop (KEDAI, PHARMACY, STATIONERY SHOP) or a well-known chain. Other shop names are left blank, and a person can type them. In 7.8 the AI picked the line, but it was right on only 7 of 18 practice receipts, so that version was never installed. A date in the future goes to review, and a receipt with the same seller and receipt number as another one is shown as a possible duplicate. When the app opens, the AI looks at one small trial picture, so the first receipt does not have to wait for its slow start. The seller, date and amounts are not affected.

Photos from the phone (7.10): on "Add bills or receipts", choose "Show the QR code" and scan it with the phone's camera. The laptop and the phone must be on the same Wi-Fi. This opens a second, separate door on port `phone_port` (8766) that can only take in photos and PDF files; it shows no receipts. Its address holds a new secret each time. It closes with the button, after 30 minutes without a photo, or with HESB Lens. The connection is plain HTTP inside your own Wi-Fi, so do not use it on a public network that you do not trust. The first time, Windows may ask whether Python may use the network: choose Allow.

Live test (7.11): other people add receipts that the system has never seen, compare the seller, date, address and total with the paper, and choose Right or Wrong. The page shows how many answers are right, how many mistakes had no warning, and the time for one receipt. The answers are copied when the reading is finished, so a correction or a second reading does not change the score. "Cannot tell" is not counted. After "Finish the test" nothing can be changed, and the result can be printed. Deleting a receipt removes its picture and its answers; only the judgements stay. The judges choose the receipts and make the judgements, so this is not the same as the final test on receipts with known answers.

After reading, "Check doubtful answers one by one" shows one doubtful answer at a time beside its place on the receipt.

Look (7.5): the front page and the working pages use the design supplied by the project owner. `static/ui.css` and `static/landing.css` come from that design, `style.css` and `landing-lens.css` hold what HESB Lens adds, and `icons.svg` holds the icons (Lucide). Fonts and icons are local files, so nothing is loaded from the internet; their licences are in `static/licenses.txt`. The pages may not use inline styles, because the page rule in `web/app.py` blocks them. The moving background stops while receipts are read, because the AI needs the graphics chip.

Speed: when HESB Lens opens it loads the AI and the text reader, so the first document does not wait for them. The AI stays in memory for `ai_keep_minutes` (30) after its last work, and leaves it when HESB Lens closes normally. On a laptop with little memory, set it to 5.

Photos: send the original file from the phone (in WhatsApp choose Document, not Photo). A photo sent the normal way is made much smaller, and faint letters and numbers get lost.

## Energy (7.17, thermal energy since 7.18)

**Energy** shows 12 months of electricity, gas, LPG, steam and chilled water from the approved bills of a folder: kWh, GJ, carbon, charges, highest kW, and energy for each unit made (SEC) when you type the production of each month. It also says which months have no bill, which bills overlap or were added twice, and which month is unusual. Excel gets the sheets "Energy by month" and "Energy by bill", with the document ID of every figure.

Overview and the front page show energy first when a bill is approved: electricity, carbon, energy by month, and a bar for the EECA limit. A folder is a place, so each folder has its own bar. It is orange from 80% of the limit and red from 100%. 80% is our choice, not a rule of the Energy Commission.

**Open report to print** (on Energy, also linked from Reports) makes the same 12 months as pages for printing or saving as PDF: the totals, the EECA limit, the months, each kind of energy, the accounts, what is still to check, every bill behind the figures, how they are made, and places to sign. It adds up nothing new. It is not an official form of the Energy Commission.

- 1 kWh = 0.0036 GJ, 1 MMBtu of natural gas = 1.055 GJ, 1 kg of LPG = 0.045544 GJ, 1 tonne of steam = 2.7771 GJ (saturated, 10 bar), 1 RTh of chilled water = 0.01266 GJ, and the limit of 21,600 GJ in 12 consecutive months: Energy Commission, GP/ST/No.44/2024 (Pind. 1/2026) and P.U.(A) 466/2024. SEC as in the Guidelines on Energy Efficiency and Conservation Report, 4.1.6.
- Carbon: Energy Commission, Grid Emission Factor in Malaysia 2022-2024 (provisional). A later year uses 2024. Choose the grid in `settings.toml`: `grid = "Peninsular Malaysia"`, `"Sabah"` or `"Sarawak"`.
- A bill belongs to the month in the middle of its period, and its energy is never split. Only approved bills count. The AI adds nothing up.
- The page is a help for the 12-month baseline. It is not a legal decision about the Act. Diesel, solar and other energy are not included.
- Carbon of gas (0.0562 tCO2e/GJ) and LPG (0.0632): Simplified ESG Disclosure Guide, which does not say on which heating value. Steam and chilled water count as energy, but their carbon is left out, because no published factor was found. The page says so.
- Gas in m3 is not counted. The official table gives 0.047233 GJ/m3 and also 1,000 GJ/MMscf, which is 0.0353 GJ/m3, so the MMBtu of the bill must be entered.

Reading electricity bills: the tariff and the maximum demand are read too. The energy used is Verified only when the number stands beside kWh and is not a meter reading, a tariff block, an average, a price or an amount. One digital PDF with the bills of several months is split into one document for each bill. The seller of an electricity bill is the electricity company when its full name is printed, not the customer at the top. The lines of charges on a bill never stop it.

**Real AI, version 7.17.0, on the laptop, run once on 6 real TNB bills that were not used to adjust anything:** 72 of 78 answers right from the PDF (all 72 Verified) and 72 of 78 from pictures of it (71 Verified, one right date went to review). The 6 missing answers are the maximum demand, which the AI left empty on every bill. No wrong energy use was Verified. Six bills of one building, one layout: a small test.

Since 7.18, when the AI gives no maximum demand, the program looks for the meter row in kW. It is Verified only when new reading - old reading = that number; from a line that only says maximum demand it goes to review. This was made with the practice bills after the test above, so 7.17.0 keeps the only fair score.

Tested without the AI (the right answers were given, to test only the checks), on 12 real TNB bills that Petaling Jaya City Council published, and 1 sample bill from TNB. Six bills of one building were used to adjust the rules; the six of the other building were read once afterwards. On those six, 78 of 78 answers were Verified from the PDF and 77 of 78 from pictures of it, and none of 655 other numbers on the pages was Verified as the energy used. Both buildings have the bill layout of 2024-2025. This tests only the checks. The layout since July 2025, medium-voltage bills and SESB or Sarawak Energy bills are not tested.

**No real gas, steam or chilled water bill was found, so reading them is tested only on bills drawn for this project. Their layout is a guess.**

**TNB bills since July 2025 (7.20):** the new layout prints several kWh numbers in one row (without service tax, with it, together), parts of the month beside the fuel charge (AFA), the use of six months, and a limit of 600 kWh. The bill of July 2025 has two totals, for the old and the new tariff. Only the total for the whole period is Verified now, and when one meter row proves it (new reading - old reading = use), that row wins over the AI. The layout comes from the samples in TNB's "Guide to Electricity Tariff" (www.mytnb.com.my/tariff). `samples/electricity-2025.zip` has 8 bills drawn after it, with invented numbers. On them, the checks of 7.19.1 passed 65 of 374 wrong numbers as Verified, and those of 7.20 none; the rules were made on the same layout, so this is no fair score. **No real customer bill of this layout has been tested yet.** Bills for medium and high voltage are not tested either.

`tools/make_bills.py` draws 68 sample bills (`samples/electricity-*.zip` and `samples/thermal-*.zip`, answers in the CSV files). The factory has the electricity figures of the worked example of the Energy Commission: 8,323,446 kWh = 29,964.41 GJ, and `thermal-gas` its gas: 17,287 MMBtu = 18,237.79 GJ. `tools/try_bills.py` scores bills with known answers. A score on the drawn bills says nothing about real bills.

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
- Real invoices. Real electricity bills of other layouts (see Energy above).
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

## New in 7.22: a full history and energy warnings

**History.** Every document keeps a list of its steps: added, read (every value, with the program version and the AI), read a second time, corrected (before and after), approved, approval taken back, sent to be read again, moved, warning marked as fine, deleted. It is at the bottom of each document, under **Reports > History of all documents**, on the Excel sheet "History", in the print of one document, and in the 12-month energy report ("History of these bills" and the bills that were deleted).

- The steps are stored in the same transaction as the change (`history.py`), so there is no change without its step. The app has no button to edit or remove them. A person who opens the database file with another program could still change it, so this is a record and not a seal.
- HESB Lens has no user names. A step says "by a person", not who.
- When an energy bill is deleted, its history keeps every value. When another receipt is deleted, its values, file name and texts are emptied, and only the steps and times stay.
- Documents from before 7.22 get what is still known, once, when the new version is opened: when they were added, the newest reading, the corrections and the approval. Earlier readings and deleted documents were never kept.
- Reading a document again replaces a correction, as before. The history now shows it.

**Energy warnings**, on Energy, Checks, the document, the printed report and in Excel. They never change an answer.

- *Unusual use*: 30% or more above or below normal. Normal is the middle one (median) of the other bills of the same account and folder that start within a year, for each day, so a bill of 35 days is not unusual only because it is longer. It needs 3 other bills. "This is fine" hides the warning until the number changes; the printed report still lists it and says when it was marked.
- *Close to the EECA limit*: from 80% of 21,600 GJ in 12 consecutive months, for each folder. At or above the limit, also in an earlier run of 12 months. With 3 to 11 months, the pace of the months that have a bill is used, and the text says that it is an estimate.
- 30% and 80% are choices of this project (`JUMP` and `NEAR` in `energy.py`), not rules of the Energy Commission. On the 12 real TNB bills of two buildings (6 months each) it points out one month: December 2024 of one building, 35% above normal.

## New in 7.15: Ask, Checks and company rules

- **Ask** answers a question about all approved receipts, with a chart and the receipts behind it. Rules read the question first (`asking.py`, `periods.py`). The AI is asked only what an unknown word means. Amounts are added up by ordinary code. When a word stays unclear, no amount is given.
- **Checks** lists receipts that look odd: the same paper twice, a date after the day it was added, or a total 3 times the usual for that shop (`detective.py`). Two photos count as the same paper when they share a printed time and at least 70% of their printed numbers and codes, so receipts without a time are found only by seller, date and total, or by receipt number.
- **Company rules** (`company_rules.py`) belong to one folder or to all receipts. A broken rule is a warning. It never changes an answer or the state of a receipt.
- `python tools/try_questions.py` asks the real AI 46 questions; `--new` and `--last` ask 30 more each; `--words` works without the AI.

## New after 7.24: energy-saving measures and energy per square metre

**Energy-saving measures** (Energy > Open the list, `/energy/measures`). A list for each folder with the category, type, description, investment cost, status, energy and money saved in a year, and payback. It also stands in the 12-month report and on the Excel sheet "Saving measures".

- The columns, the four statuses, the reason for a rejected measure and the month of a completed one follow the Guidelines on Energy Efficiency and Conservation Report (GP/ST/No.45/2024), 4.1.9. Simple payback = investment cost / money saved in a year.
- A person types the measures. The program does not suggest them and does not prove a saving. Without a typed money saving, it is estimated as energy saved × the average price on the newest 12 months of bills of that folder. That price holds fixed charges too, so the estimate can be too high. The page says so.
- When the planned measures save as much as the place uses, a warning asks to check the numbers.
- When a folder is deleted, its measures stay, in no folder. Its floor area is deleted.

**Energy per square metre** (on Energy). Type the gross floor area and the kind of building. The page shows kWh and GJ for each square metre in 12 months, also by month. With all folders open, every building has its own figure.

- Energy / gross floor area, and the stars of office buildings with and without chilled water supply: GP/ST/No.48/2024 (Pind. 1/2026). Other buildings get no stars, because there is no table for them. Stars need 12 complete months. They are not an official label; the label is for offices of 8,000 m² or more.
- The guidelines were read as text, without their pictures.

## New after 7.25: automatic backup and bringing it back

The page **Backup** asks for a second place: a USB drive, a OneDrive folder or any other folder. From then on HESB Lens makes the copies itself while it is open (`backup.py`).

- **When:** at the start and after a change, at least 2 minutes apart, and less often when a copy takes long. Nothing is copied when nothing changed. "Back up now" does it at once.
- **What:** one ZIP file with the database and every document, in the folder `HESB Lens backup`. The database is copied with SQLite's own backup function, so it is right even while a document is being read. `settings.toml` is in the ZIP too, but it is not put back by itself.
- **Safe writing:** the ZIP gets its name only after it was written completely and read back. A drive that is pulled out halfway leaves no backup that looks fine.
- **When it did not work:** every page shows "No backup was made" with the reason, as long as there are changes that are in no backup. A drive that is unplugged while nothing changed is no problem and gives no warning. When it is plugged in again, the backup is made within about 20 seconds.
- **The right drive:** a small file marks the place, so the drive is found again under another letter, and another USB drive with the same letter is not used.
- **How many:** the 3 newest, and the last one of each of the 7 newest days. Backups of another HESB Lens in the same place are never removed.
- **Bring back:** the backup is unpacked and every file is checked first. It takes over at the next start. What was there before is moved to `data\before-restore-...` and is not deleted. On a new computer: install HESB Lens, open **Backup**, choose the same place, and bring the newest one back.
- **By hand:** the folder `data` inside the ZIP can also be copied over an empty `data` folder.
- **Limits:** the backup is not encrypted, so whoever has it can read the bills. HESB Lens cannot see whether OneDrive really sent the file to the internet. It makes no copy while it is closed. Changes of the last 2 minutes can be missing.

The place is kept in `data\backup.json`, not in the database, so the database has no new table or column.

## New in 7.29.0: a 3D opening screen

- While HESB Lens opens, its 3D H turns on the screen. It is shown for at least 1.5 seconds, also when the pages are ready sooner. When they need longer, it adds no waiting.
- Opened in a browser, the front page shows the same animation once for each tab.
- When "Animation effects" is off in Windows (Settings, Accessibility, Visual effects), the H stands still.

## New in 7.28.1

Only the setup file changed: after removing HESB Lens, it can be installed in the same folder again, and the bills that were kept come back. The setup refused that folder before.

## New in 7.28.0: a window of its own

HESB Lens opens like other programs: its own window, name and icon in the taskbar, no browser and no black window.

- `window.py` shows the pages with WebView2 (through pywebview), a part of Windows 10 and 11. The pages are the same as before, and still only this computer can open them.
- Closing the window stops HESB Lens and gives the AI's memory back. When a page has changes that are not saved, it asks first.
- A second click on the icon brings the open window to the front. Two copies with different bills are told apart: the second one says which folder is open.
- Without WebView2, HESB Lens opens in the browser and a message stays open; OK stops HESB Lens. `python -m hesb_lens --browser` always uses the browser.
- Messages for a technician go to `data\hesb-lens.log`.
- The setup file installs `runtime\HESB Lens.exe` (`installer/launcher.c`), which is Python with its own name and icon.
- `installer/try_window.py` opens, uses and closes the real window on Windows.

## New in 7.27: everyday Malay, and a check of the meaning

A handwritten laundry receipt with "2 psg b.kurung" beside "Basuh dan kering" was explained as "2 packs of Baking Flour", group Food. The AI had seen only the short form and the company name.

- **Short forms** (`malay_short.toml`, `short_forms.py`) are written out first: psg = pasang (sets or pairs), b.kurung = baju kurung, grg = goreng. You can add your own lines. When the whole name is then on a list (`malay_words.toml`, or `malay_local.toml` with about 210 names people use every day), the English comes from the list and not from the AI.
- **The page around the item** is used too: the printed words in front of a handwritten item, and what the top of the page says that the shop does. For an ordinary printed receipt the question only gets more hints from the list. `malay_local.toml` never changes what was read.
- **Check of the meaning** (`doubt` in `understand.py`), by the word list and the page and not by the AI. An item goes to a person when it holds a short form that nobody listed (handwriting, or a name with other short forms), when an uncertain name has a word that is on no list, when the English says something else than a listed Malay word in the name, or when a laundry gets a food group. The document then waits under "Needs review", and the summary shows the printed name. Lines of a utility bill are not checked.
- **Limits:** a wrong meaning of a word that is not on the list is not always noticed. The check looks at names only, never at amounts.
- `python tools/try_short_forms.py` scores invented short forms with the real AI, `python tools/try_items.py` the printed names.
- The table `items` has one new column, `doubt`. An older database gets it when it is opened.
- Documents that were read before keep their old English names. Use **Read again** on them.

**7.27.1:** lemak is coconut milk (never lard), kobis and acar dishes, jag. Pork, lard or bacon in an English name goes to a person when the document does not name it, also when the print is clear.

## Not in this repository

The receipt pictures and labels used for measuring (`receipts-30-items`, `receipts-50` and the others), the results, and everything in `data\` are left out. `EVALUATE.cmd` needs `receipts-30-items`, so it does not work from a fresh copy. The app, `CHECK.cmd` and `TEST.cmd` do not need them.
