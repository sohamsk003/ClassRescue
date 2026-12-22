# ClassRescue

A simple, reliable Streamlit prototype that helps a timetable coordinator handle day-of disruptions without clashes.

The LLM (**Gemini**) is used **only** to parse the coordinator's message into validated JSON. All scheduling, clash checking, repairing, rejected-option explanations, and student notice generation run in plain Python.

## Files

| File | Purpose |
| --- | --- |
| `data.py` | Initial timetable, free periods, and room types (`Lab 1`, `Lab 2` vs classrooms `301`–`303`) |
| `scheduler.py` | Plain-Python scheduling rules, clash checker, repair logic, rejected-candidate log, Undo/Approve helpers, and `< 40`-word notice template |
| `parser.py` | Gemini API parser (via `google-genai`) + strict JSON validation + keyword-based fallback parser |
| `app.py` | Streamlit UI with highlighted changes, rejected candidates list, Approve/Reject staging, Undo, Reset, and copyable notice |
| `test_scheduler.py` | Acceptance tests A–E plus clash-check, validation, and Approve/Reject/Undo tests |
| `requirements.txt` | Python dependencies for local runs and Streamlit Community Cloud |

## Run Locally

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. *(Optional)* Configure Gemini secrets by copying `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and adding your key:
   ```toml
   GEMINI_API_KEY = "your-gemini-api-key"
   GEMINI_MODEL = "gemini-2.5-flash"
   ```
   Without a key (or if the API fails), ClassRescue automatically uses the keyword-based fallback parser.
3. Start the app:
   ```bash
   streamlit run app.py
   ```

## Run Tests

```bash
python test_scheduler.py
```
or with pytest:
```bash
pytest -v
```

## Acceptance Scenarios to Try in the UI

1. `Patil sir is on leave after 11` → Proposes **Deshmukh** for `SY-B DSA 11-12` (click **Approve & Apply**).
2. `Lab 2 PCs are down today` → Proposes moving `SY-A DBMS Lab` to `12-13` in **Lab 1** with **Kulkarni** (shows `303` rejected as wrong room type).
3. Click **Undo last** to return to after step 1, then enter `Deshmukh sir is absent` → Repairs `SY-B DSA 11-12` using **Joshi**.
4. `Joshi sir is absent` → Reports **no solution** for `SY-B DSA 11-12`, and assigns **Kulkarni** to `SY-B Maths 12-13`.
5. `Sir is not coming` → Asks which teacher and changes nothing.

## Deploy on Streamlit Community Cloud

1. Push this folder to a GitHub repository (`.gitignore` excludes `.streamlit/secrets.toml`).
2. Go to [share.streamlit.io](https://share.streamlit.io/) and click **New app**.
3. Select your repository, branch, and set **Main file path** to `app.py`.
4. Open **Advanced settings → Secrets** and paste:
   ```toml
   GEMINI_API_KEY = "your-gemini-api-key"
   GEMINI_MODEL = "gemini-2.5-flash"
   ```
5. Click **Deploy**.
