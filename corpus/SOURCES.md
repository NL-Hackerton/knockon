# Evaluation corpus: Enron spreadsheets (CC0)

These 24 workbooks are real business spreadsheets from the Enron corpus, used only to measure
how well the graph predicts what a cell edit changes (`knockon bench`).

- Source: [SheetJS/enron_xls](https://github.com/SheetJS/enron_xls), `nuix/` folder, commit
  `5b73fc395cbe4727a986ab02a5028c1c1585617f`. The repository is published under CC0 1.0. The `nuix/` set was
  extracted from the Nuix-cleaned version of the Enron email corpus, which removed personal data such as
  birth dates and Social Security numbers.
- Selection: a seeded random sample of `nuix/` files between 150 KB and 2.5 MB (67 files) was converted
  with LibreOffice 24.2 (`soffice --headless --convert-to xlsx`), then kept if it had at least 900 formulas, no
  cell text matching e-mail, phone-number or SSN patterns, and was not a near-duplicate of a file already kept
  (same formula count within 50 and same sheet count). 24 files remain.
- Each file is identified by the git blob SHA of its original `.xls` in the source repository (the original
  file names contain mailbox owner names and are not repeated here). `git -C enron_xls cat-file -p <blob>`
  retrieves the original.
- Author and last-modified-by fields in `docProps` were blanked; sheet content is untouched.
- Conversion is lossy in places LibreOffice cannot represent; results are reported for the converted files.

| File | Source blob | Sheets | Formulas | SHA-256 of .xlsx |
|---|---|---|---|---|
| `enron_058.xlsx` | `a608f262e13ec8dcab4e20a70898a730b0e5da82` | 15 | 41,597 | `cfaf464525da7a52…` |
| `enron_057.xlsx` | `00048824ca45202feed663caf6f4315d28ba5da9` | 15 | 39,125 | `455a25cf8a113a8b…` |
| `enron_026.xlsx` | `171649657fdc0007be168f6dddff3ae8134e5e30` | 9 | 21,301 | `c10cba96b27bf417…` |
| `enron_014.xlsx` | `9a740834bf2d0538024154a59addb910e8e45a19` | 15 | 17,111 | `27dfa61a919d5022…` |
| `enron_055.xlsx` | `59668acc3adc10d80b1830ecf0f5d48f3b9ee5b6` | 15 | 17,058 | `bb93563561cc4585…` |
| `enron_021.xlsx` | `9a866275ebf67582c16c7c32072cfa694ba83991` | 15 | 15,747 | `005177ae3c4762c6…` |
| `enron_032.xlsx` | `ba52ed9307123032df79b2b7a11f3eeb3b29753f` | 6 | 15,426 | `d558ddb3ebc5e84c…` |
| `enron_059.xlsx` | `48e0b36ff66aed16c38e0e1178dcb59e233362e0` | 2 | 12,822 | `bf3091fe9b51a209…` |
| `enron_024.xlsx` | `2490c9470b72c06f761fc092fb330bfe684da836` | 4 | 11,815 | `3a16b61e03397cdc…` |
| `enron_008.xlsx` | `505eab190991974e2964753cd71c6b6f1fe4bb23` | 1 | 8,506 | `ccae95ac4f6f04eb…` |
| `enron_030.xlsx` | `a7bd17655d18d05cc5e8fdcdaaee94f46cccaaec` | 8 | 6,324 | `8061a3d9ad9e1964…` |
| `enron_009.xlsx` | `116e97ab2c265d41a60454a30162f59c54ab1d7f` | 12 | 3,356 | `d7bcef91f21e68c2…` |
| `enron_036.xlsx` | `954735ca9d08b9f86e54463348bd3b3a00b4b36c` | 12 | 3,349 | `c349b8ededaca68b…` |
| `enron_038.xlsx` | `913fdd4d81910dc1fb05d804f49b13f02c768ff7` | 1 | 2,576 | `a3700ab535ade074…` |
| `enron_001.xlsx` | `b39a240ee58c42d66b65273d81ae4dbb179929cc` | 3 | 2,513 | `e8377a3ff2c43324…` |
| `enron_023.xlsx` | `9cd483b2cd097cc61c2524beb4c878194cd07320` | 2 | 2,372 | `230cbc58f270f44d…` |
| `enron_046.xlsx` | `2abd3ebd5b1e895dd326adc16afaeaaac62b72bc` | 2 | 2,144 | `d5656e79783e2523…` |
| `enron_042.xlsx` | `e199600f2b2c37513d5e1af2b0d1f26dfce7049c` | 10 | 1,956 | `5180942597a8590e…` |
| `enron_047.xlsx` | `6bd2766f8ddbfc8176df48540c2a05ece66bfe46` | 15 | 1,724 | `f275b29dbf1bce59…` |
| `enron_010.xlsx` | `bf5793d4457b91d3d6e4e67d483f133704d16d17` | 1 | 1,601 | `2be9ff9b96989592…` |
| `enron_066.xlsx` | `227cae778f1d93f0935d973b23c0f5fed2fd75f7` | 15 | 1,314 | `4f93e65b1c68ab1a…` |
| `enron_000.xlsx` | `c0c3cc25bbbf316653bea07041a0459ac75cfd5b` | 10 | 1,135 | `7b11be9739be8bdd…` |
| `enron_012.xlsx` | `9d88f67a4ef92301f86486b4d5acdb7f62fb6eed` | 2 | 1,015 | `7305026125f4dc67…` |
| `enron_060.xlsx` | `a44aa3932770e757d71cd66e7d73dd392d810096` | 4 | 960 | `c2cbdcc8cd362a88…` |
