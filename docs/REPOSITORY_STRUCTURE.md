# Recommended Repository Structure

```text
careops-ai/
├── AGENTS.md
├── README.md
├── .env.example
├── .gitignore
├── docker-compose.yml
├── pyproject.toml
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── api/v1/
│   │   ├── agents/
│   │   ├── orchestration/
│   │   ├── domain/
│   │   ├── services/
│   │   ├── repositories/
│   │   ├── schemas/
│   │   ├── models/
│   │   ├── tools/
│   │   ├── infrastructure/
│   │   ├── simulation/
│   │   ├── evaluation/
│   │   └── observability/
│   ├── migrations/
│   └── tests/
├── frontend/
│   ├── src/
│   └── tests/
├── docs/
├── specs/
├── experiments/
│   ├── configs/
│   ├── scenarios/
│   └── results/
└── scripts/
```

Keep domain entities independent from SQLAlchemy models where reasonable. Use repositories for persistence and services for business rules. Do not create abstraction layers without a concrete need.
