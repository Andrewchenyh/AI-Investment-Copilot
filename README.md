# AI Investment Copilot

AI Investment Copilot turns questions about stocks and options into research briefs with market data, calculations, and charts. The Streamlit dashboard shows figures as they arrive and lets readers inspect the tool results behind the answer.

**Latest live benchmark.** 50 of 50 golden queries passed the deterministic checks on November 30, 2026. [Golden queries](evals/golden_queries.jsonl) · [Saved run with answers, traces, and timings](evals/results/latest_golden_eval.json)

## Example question

> Is it a good time to write a \$220 cash-secured put on AMZN?

The dashboard shows the selected contract, its quote quality, and a payoff chart. **Figures and sources** lists values such as the premium, break-even price, and cash required. **Activity** shows which tools ran and what they returned. The copilot also handles questions about technical indicators, historical volatility, and comparisons across tickers.

## How it works

```mermaid
flowchart TD
    UI["Streamlit Research Dashboard"] -->|"HTTP + SSE"| API["FastAPI API"]

    API --> AUTH["API Key + Redis Rate Limit"]
    API --> SERVICE["Analysis / Comparison Service"]
    API --> OPS["History + Metrics Endpoints"]

    SERVICE --> AGENT["Custom ReAct Agent"]
    AGENT --> STEP["Pydantic AgentStep"]
    AGENT --> GUARDS["Constraint + Workflow Guards"]
    AGENT --> REGISTRY["Typed Tool Registry"]

    REGISTRY --> PRICE["Current Price"]
    REGISTRY --> VOL["Historical Volatility"]
    REGISTRY --> TECH["Technical Indicators"]
    REGISTRY --> CHAIN["Options Chain"]
    REGISTRY --> CSP["Cash-Secured Put Analysis"]

    PRICE --> DATA["Market Data + Deterministic Quant Logic"]
    VOL --> DATA
    TECH --> DATA
    CHAIN --> DATA
    CSP --> DATA

    REDIS["Redis"] <--> AUTH
    REDIS <--> REGISTRY
    REDIS <--> OPS

    SERVICE --> OBS["Trace IDs + JSON Logs + Metrics"]
    REGISTRY --> OBS
```

The agent uses each tool result to decide what to fetch next. Pydantic validates tool inputs and outputs, Python computes the financial metrics, and Streamlit builds charts directly from the results. The options tools flag wide, crossed, or missing quotes and label each premium’s source. FastAPI streams progress and assigns a trace ID for debugging. [Agent](agents/react_agent.py) · [Options tools](tools/options_tools.py) · [Dashboard](apps/streamlit_app.py)

## Evaluation

The benchmark grew from 10 to 50 queries. It includes 25 cash-secured put questions covering contract selection, exact strikes, and expiration windows. Five cases each cover technical indicators, historical volatility, ticker comparisons, invalid symbols, and company-name resolution.

Each case checks whether the agent completed, made the expected tool calls with matching arguments and outcomes, and covered the required terms and concepts. An optional Gemini judge scores answer quality separately. [Evaluator](evals/run_golden_eval.py)

One passing ORCL answer reported that the spot price was 53.96% below the strike. The gap relative to the strike was 35.05%. The next evaluation priority is checking numeric claims, including units and percentage baselines, against tool results. [Example from the saved run](evals/results/latest_golden_eval.json#L441)

After local setup, run the automated tests or reproduce the benchmark with a separate output file.

```bash
python -m pytest
python -m evals.run_golden_eval --output evals/results/local_golden_eval.json
```

Add `--limit 5` for a shorter run, `--judge` for separate answer scoring, or `--delay-seconds 10` to pace provider requests. To save a run for reporting, add `--save-db` and run `python -m evals.generate_report`.

## Run locally

Use Python 3.12, a Gemini API key, and Redis. For a fresh checkout, run these commands from the repository root.

```bash
python -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Set `GEMINI_API_KEY` and `COPILOT_API_KEY` in `.env`. Start Redis with `redis-server` in a separate terminal or `docker compose up -d redis`.

Start FastAPI and Streamlit in separate terminals with the virtual environment active in each.

```bash
python -m uvicorn api.app:app
```

```bash
python -m streamlit run apps/streamlit_app.py
```

For a containerized backend, run `docker compose up --build` and start Streamlit locally. [Local dashboard](http://localhost:8501) · [API docs](http://127.0.0.1:8000/docs)

Market data can be delayed or incomplete. The project is for research and education.

## Author

Andrew Chen · Statistics and Economics, UC Davis. [LinkedIn](https://www.linkedin.com/in/andrew-yihanchen) · [GitHub](https://github.com/Andrewchenyh)
