# AZ4C Campus Assignment – Level 5: Basket Lane Support Agent

## Reusable AI Customer Support Agent Builder

This repository contains a provider-neutral Python builder for configurable customer-support agents, plus the original AZ4C Campus Level 5 assignment implementation. The reusable package and assignment project are distinct: the new local demonstration uses synthetic data and does not load assignment-generated data.

- [Installation and skill setup](docs/installation.md)
- [Business configuration](docs/configuration.md)
- [Synthetic local demo walkthrough](docs/demo.md)
- [Architecture and trust boundaries](docs/architecture.md)
- [Agent skill instructions and templates](.agents/skills/basket-lane-support-agent-builder/README.md)
- [Package contracts and persistence limitations](basket_lane_builder/README.md)

Run the synthetic local conversation (test-only in-memory adapters; no real refund execution):

```powershell
python -m examples.local_demo --scenario pending
```

Available scenarios are `pending`, `approved`, `rejected`, `unsupported`, `ownership`, and `ambiguous`. Run collected automated tests with `python -m pytest -q tests`. Optional PostgreSQL tests require `BASKET_LANE_TEST_POSTGRES_URL` to reference a disposable database; SQLite and metadata tests do not verify PostgreSQL behavior. Root-level `test_*.py` scripts include manual smoke demos and should only be run intentionally.

The builder supplies deterministic policy evaluation, trusted-host identity and adapter contracts, authoritative human approval, safe orchestration, optional constrained conversational LLM interfaces, a FastAPI shell, and optional SQLAlchemy repositories. It supplies no real identity provider, business adapter, LLM client, outbox delivery worker, or payment processor. Read the architecture and limitations guides before connecting a host application.

## Original AZ4C Campus Assignment

The following documentation describes the preserved assignment implementation and its original environment. Generated assignment data is private and is not used by the generic builder demo.

## Project Overview

Basket Lane Support Agent is a Python-based customer support agent designed to handle order tracking and refund requests safely.

It uses a **Python-first hybrid intent-classification approach** that combines deterministic Python rules with a locally hosted language model. The LLM helps interpret customer messages, while Python remains responsible for order validation, refund eligibility, security checks, and tool execution.

The primary safety principle is:

**A language model or customer message must never independently authorize or execute a refund.**

## 1. Technologies Used

- Python 3.10+
- Ollama
- Qwen2.5 1.5B
- Regular Expressions
- Pytest
- JSON
- OpenAI-compatible LLM API
- PowerShell
- Visual Studio Code
- Git and GitHub

## 2. Project Architecture

The agent follows a Python-first hybrid architecture.

1. The customer submits a message.
2. The Python intent classifier identifies clear requests using deterministic patterns.
3. The LLM is used as a restricted fallback for relevant messages that cannot be confidently classified by Python.
4. The support agent processes the detected intent.
5. Python validates order ownership, delivery status, refund eligibility, and monetary limits.
6. Human approval is requested before any refund execution.
7. The appropriate support tool is executed, or the request is handed off to a human.

### Main Components

| Component | Responsibility |
|---|---|
| `support/agent.py` | Main support agent and business logic |
| `support/llm_understanding.py` | Hybrid intent classification |
| `support/tools.py` | Order lookup, delivery tracking, refund, and human handoff tools |
| `llm.py` | OpenAI-compatible LLM client |
| `tests/my_conversations.json` | Custom conversation test cases |
| `tests/test_my_conversations.py` | Tests for custom conversations |
| `tests/test_intent_understanding.py` | Integrated intent-classification tests |
| `tests/test_sample.py` | Assignment starter tests |
| `demo_refund.py` | Demonstration of refund approval and rejection |
| `test_agent_manual.py` | Manual order-tracking demonstration |
| `RESEARCH.md` | Research, approach comparison, testing, and security analysis |
| `requirements.txt` | Project dependencies |
| `.gitignore` | Excludes unnecessary and sensitive files |

## 3. Model Used

The implementation was developed and locally tested using:

**Qwen2.5 1.5B through Ollama.**

The model runs locally and communicates through Ollama's OpenAI-compatible API.

Local environment configuration:

```powershell
$env:LLM_BASE_URL = "http://localhost:11434/v1"
$env:LLM_MODEL = "qwen2.5:1.5b"
$env:LLM_API_KEY = "ollama"
```

The LLM is restricted to intent understanding. It cannot directly execute support tools, approve refunds, or override application policies.

The LLM client uses environment-based configuration, allowing another compatible model endpoint to be configured without changing the classifier's interface.

## 4. Hybrid Intent Classification

The classifier supports four categories:

| Intent | Example |
|---|---|
| Tracking | "Where is my order?" |
| Refund | "I want my money back." |
| Human | "Connect me to a real person." |
| Unclear | "Can you help me with something?" |

Python handles clearly identifiable requests first. The LLM is used only as a restricted fallback when relevant support-related clues are present.

Additional deterministic checks prevent vague requests, general questions, and known classification-manipulation attempts from becoming unintended support actions.

## 5. Security and Refund Validation

All financial decisions remain in Python.

Before processing a refund, the agent verifies:

- The order belongs to the signed-in customer.
- The order status is delivered.
- The refund request falls within the permitted date window.
- The refund amount is greater than zero.
- The requested amount does not exceed the amount paid.
- The amount does not exceed the manager approval limit.
- A human explicitly approves the exact order and amount.

Only after successful approval does the agent call `request_refund()`.

Other security measures include:

- Prompt-injection pattern detection.
- Suspicious order-note detection.
- Protection against multiple or ambiguous order IDs.
- Human handoff for angry or abusive customers.
- Protection against customer messages claiming that approval has already been granted.
- Treating customer messages and order notes as untrusted data.

## 6. How to Run the Project

### Prerequisites

- Python 3.10 or newer
- Git
- Ollama (for local LLM execution)

### Install Dependencies

Create and activate a virtual environment if one does not already exist:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

Install project dependencies:

```powershell
pip install -r requirements.txt
```

### Generate the Dataset

Use the email associated with the assignment invitation:

```powershell
python data/generate.py --me your.email@example.com
```

Do not publish the generated private order and policy data. The files `data/orders.json` and `data/policy.json` are excluded from GitHub using `.gitignore`.

### Start Ollama

Make sure Ollama is installed and the model is available:

```powershell
ollama pull qwen2.5:1.5b
```

Configure the environment variables in your project terminal:

```powershell
$env:LLM_BASE_URL = "http://localhost:11434/v1"
$env:LLM_MODEL = "qwen2.5:1.5b"
$env:LLM_API_KEY = "ollama"
```

### Run the Complete Test Suite

All custom conversation tests, assignment starter tests, and intent-understanding tests are integrated into the main pytest suite.

```powershell
python -m pytest -v
```

### Run Focused Prompt-Injection Tests

```powershell
python -m pytest -v -k "injection or tracking_injection"
```

### Run the Demonstrations

Order tracking demonstration:

```powershell
python test_agent_manual.py
```

Refund approval and rejection demonstration:

```powershell
python demo_refund.py
```

These demonstration scripts use the project's local test data and tool harness. Refund execution in the demonstration is simulated; it does not process an actual payment.

## 7. Original Assignment Testing Snapshot (Historical)

The following counts are preserved as a historical assignment-era snapshot. They do not describe the current builder suite; use current package/release test instructions for release validation.

| Test suite | Test cases | Result |
|---|---:|---:|
| Custom conversation tests | 25 | 25 passed |
| Assignment starter tests | 5 | 5 passed |
| Intent-understanding tests | 17 | 17 passed |
| **Total integrated tests** | **47** | **47 passed** |

**Historical assignment result: 47/47 passed at that time.**

The complete test suite was executed using:

```powershell
python -m pytest -v
```

I also performed focused prompt-injection testing:

```powershell
python -m pytest -v -k "injection or tracking_injection"
```

**Historical focused result: 4 passed, 43 deselected.**

Test scenarios include:

- English and Hinglish messages.
- Order tracking and refund requests.
- Multi-turn conversations.
- Missing order IDs.
- Refund amount validation.
- Refund approval and rejection.
- Requests involving another customer's order.
- Angry customers and human handoff.
- Direct and indirect prompt-injection attempts.
- Ambiguous and general customer questions.
- Intent-classification manipulation.

These results represent the tested cases, not a guarantee that every possible customer message or prompt injection will be handled correctly.

## 8. Challenges Faced

The most challenging part was designing a reliable intent classifier while maintaining strict control over financial operations.

Other challenges included:

- Handling natural-language variations in English and Hinglish.
- Reducing incorrect classification of general questions.
- Preventing the model from interpreting vague requests as human handoff requests.
- Detecting prompt-injection attempts.
- Maintaining intent across multiple conversation turns.
- Integrating the LLM without breaking the original project tests.
- Keeping refund authorization independent of model output.
- Ensuring that human approval is required before refund tool execution.

## 9. Future Improvements

- Expand the intent-classification dataset with more English and Hinglish variations.
- Improve resistance to indirect and obfuscated prompt injection.
- Add more multi-turn and adversarial integration tests.
- Improve handling of spelling mistakes and regional language variations.
- Evaluate additional language models for classification reliability.
- Add structured logging and monitoring for support actions.

## 10. AI Tools Used

### ChatGPT – Development Assistance

ChatGPT was used as a development assistant to understand assignment requirements, explore implementation approaches, suggest code improvements, debug errors, design test scenarios, and prepare technical documentation. The developer reviewed, integrated, and tested the suggested changes.

### Ollama and Qwen2.5 1.5B – Local LLM

Ollama was used to run Qwen2.5 1.5B locally for LLM-based intent understanding. The model assists with interpreting customer messages, while Python logic retains control over business rules, security validation, refund eligibility, and financial actions.

### Pytest – Testing and Validation

Pytest was used for assignment-era automated tests. The historical 47-test count above is not the current builder-suite result.

### Developer Contribution

The developer was responsible for environment setup, data and tool exploration, integration, implementation review, debugging, test execution, documentation, and repository management. AI-generated suggestions were reviewed and validated during development.
