# MedLoan AI — Group 11 

BITS Pilani WILP · AIMLCZG521 Conversational AI · Assignment 1  
Project 11: **Medical equipment loan assistant**. It checks a mock equipment inventory by item and loan period, offers available same-category alternatives, and simulates a reservation after the user confirms.

All data is synthetic. No patient data, payments or real bookings are involved.

## Members
| Member | Reg. No. | Contribution |
|---|---|---|
| Shefeeque Mohammed | 2024ac05132 | Main assistant: inventory, understanding messages, stock checks, conversation flow and tests |
| Ansiya A.O. | 2024ac05253 | Project notebook: problem definition, design notes, notebook chat and evaluation |
| Adetwar Vaibhav Sunil | 2025ab05205 | Streamlit chat page, package list, evaluation script, and reading dates and quantities |
| Pachigolla Balaji | 2025aa05629 | 29 automated tests: conversation flow, missing details, stock and double bookings, loan dates, and invalid or unsafe requests |

## Files
| File | Purpose |
|---|---|
| `medloan_core.py` | Inventory and reservation backend, NLU extraction, ReAct tool calling, dialogue controller (`MedLoan`), model loading |
| `app.py` | Streamlit chat UI with working-memory and tool-trace panels |
| `evaluate.py` | End-to-end scenario runner (S1–S5, N1–N4) with the real model; writes transcripts and results to `docs/evidence/` |
| `tests/` | Model-free unit tests (a stub replaces Qwen) |
| `MedLoan_Group11_Final.ipynb` | Problem definition, architecture notes, notebook chat UI, scenario tests |
| `requirements.txt` | Pinned dependencies |
| `.env.example` | Optional environment variables (no secrets are required) |

## Setup
Requires Python 3.10+ (tested with 3.11). A GPU uses `Qwen/Qwen3-4B-Instruct-2507` (fp16); CPU falls back to `Qwen/Qwen2.5-1.5B-Instruct` (fp32). Greedy decoding, batch size 1, no quantization. The model is downloaded on first run.

```bash
pip install -r requirements.txt
```

## Run
```bash
streamlit run app.py
```

Try: `Electric wheelchair from <today+3 days> for 7 days`. The UI shows the exact example date.

## Demo scenarios
The reference date is the day the code runs. D = reference date + 3 days. A seeded booking holds the electric wheelchair from D to D+7.

| # | Input | Expected |
|---|---|---|
| S1 | Foldable walker from D for 5 days | 2 available |
| S2 | `I need a wheelchair`, then `D for 7 days` | Asks for missing info, keeps equipment, then shows stock |
| S3 | Electric wheelchair from D for 7 days | Unavailable; standard and lightweight wheelchairs offered |
| S4 | Standard wheelchair from D for 7 days, then `change to 10 days` | Return date moves to D+10 |
| S5 | Lightweight wheelchair from D for 7 days, then `confirm` | One simulated reservation |




## Tests
Model-free tests (a stub replaces Qwen) cover the backend, the five scenarios and negative/edge inputs. They need the packages in `requirements.txt` (Transformers is used to build tool schemas) but no GPU or model download:

```bash
python -m unittest discover -s tests -v
```

## End-to-end evaluation (real model)
Runs S1–S5 and the negative/edge cases N1–N4 in fresh sessions, repeats each one, and records pass/fail, per-turn latency, the tool trace and the run configuration (model, dtype, library versions, device):

```bash
python evaluate.py --repeats 2       # writes docs/evidence/transcripts.md and scenario_results.json
python evaluate.py --stub            # fast plumbing check without the model (N3 needs the real model)
```

Commit the files in `docs/evidence/` from the Prayogshala run: they are the transcript evidence for the report.
