
xau_trading/
│
├── config/
│   ├── base.yaml
│   ├── environments/
│   │   ├── development.yaml
│   │   ├── testing.yaml
│   │   ├── research.yaml
│   │   ├── backtest.yaml
│   │   ├── paper.yaml
│   │   └── live.yaml
│   ├── market_data.yaml
│   ├── research.yaml
│   ├── strategy.yaml
│   ├── backtesting.yaml
│   ├── risk.yaml
│   ├── execution.yaml
│   └── monitoring.yaml
│
├── data/
│   ├── market/
│   ├── backtests/
│   └── cache/
│
├── logs/
├── runs/
│   ├── research/
│   └── backtests/
│
├── src/
│   ├── __init__.py
│   │
│   ├── core/
│   │   ├── config/
│   │   ├── logging/
│   │   ├── errors/
│   │   ├── time/
│   │   ├── database/
│   │   ├── security/
│   │   ├── events/
│   │   └── container.py
│   │
│   ├── market_data/
│   ├── research/
│   ├── strategy/
│   ├── backtesting/
│   ├── risk/
│   ├── execution/
│   ├── monitoring/
│   │
│   └── bootstrap/
│
├── scripts/
├── tests/
│   ├── unit/
│   ├── integration/
│   └── fixtures/
│
├── notebooks/
├── docs/
│   ├── architecture/
│   ├── specifications/
│   └── research/
│
├── .env.example
├── .gitignore
├── pyproject.toml
├── requirements.txt
├── README.md
└── main.py
