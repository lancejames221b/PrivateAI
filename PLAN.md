# PrivateAI: KISS Analysis & Simplification Roadmap

## Current State Assessment

The codebase is **feature-rich but over-engineered** for typical use cases:

| Component | Current | KISS Alternative |
|-----------|---------|------------------|
| NER Model | `en_core_web_lg` (741MB) | `en_core_web_sm` (12MB) |
| Transformers | `torch` + `transformers` (2GB+) | Optional/Remove |
| Piiranha Model | 280MB download | Make optional |
| Configuration | Complex `.env` | Simple YAML/JSON |

---

## KISS Architecture Recommendation

### Tier 1: Core (Required) - "It Just Works"

```
┌────────────────────────────────────────────────────────┐
│  TIER 1: REGEX + DENY LISTS (Zero ML dependencies)    │
│  ✓ API Keys, Emails, IPs, SSNs, Credit Cards          │
│  ✓ Custom company names (manual entries)              │
│  ✓ Domain patterns, passwords, tokens                 │
│  Performance: <1ms per request                        │
└────────────────────────────────────────────────────────┘
```

### Tier 2: Smart (Recommended) - "Better Detection"

```
┌────────────────────────────────────────────────────────┐
│  TIER 2: PRESIDIO + SPACY SMALL                       │
│  ✓ Person names, organizations, locations             │
│  ✓ Context-aware detection                            │
│  ✓ Confidence scoring                                 │
│  Model: en_core_web_sm (12MB) or en_core_web_md (43MB)│
│  Performance: ~10-20ms per request                    │
└────────────────────────────────────────────────────────┘
```

### Tier 3: Advanced (Optional) - "Maximum Coverage"

```
┌────────────────────────────────────────────────────────┐
│  TIER 3: TRANSFORMER MODELS (Power users only)        │
│  ✓ Piiranha for multi-language (98.27% accuracy)      │
│  ✓ GLiNER for custom entity types                     │
│  Requires: GPU recommended, 2GB+ RAM                  │
│  Performance: ~50-100ms per request                   │
└────────────────────────────────────────────────────────┘
```

---

## Simple Implementation Plan

### 1. Manual Entries System (Company Names, Custom Terms)

Create a simple `config/custom_entities.yaml`:

```yaml
# Custom organization names to protect
organizations:
  - SentinelOne
  - Acme Corp
  - SecretProject
  - InternalToolName

# Custom person names
people:
  - John Smith
  - Jane Doe

# Custom domains to redact
domains:
  - internal.company.com
  - dev.secretproject.io

# Deny list - always redact these exact terms
deny_list:
  - "Project Phoenix"
  - "Operation Midnight"
  - "Q4 Acquisition Target"
```

### 2. Simplified Config (`config/settings.yaml`)

```yaml
# PrivateAI Configuration - KISS Edition
detection:
  # Tier 1: Always on, no dependencies
  regex_enabled: true
  custom_entities_file: "config/custom_entities.yaml"

  # Tier 2: Requires spacy (recommended)
  presidio_enabled: true
  spacy_model: "en_core_web_sm"  # sm=fast, md=balanced, lg=accurate

  # Tier 3: Requires transformers (optional)
  transformers_enabled: false
  transformer_model: "dslim/distilbert-NER"  # lightweight option

# What to detect (toggle on/off)
entities:
  # High confidence - regex based
  api_keys: true
  emails: true
  credit_cards: true
  ssn: true
  phone_numbers: true
  ip_addresses: true

  # Medium confidence - NLP based
  person_names: true
  organizations: true
  locations: true

# Proxy settings
proxy:
  port: 8080
  domains:
    - api.openai.com
    - api.anthropic.com
    - api.github.com
```

---

## Model Recommendations (Based on Research)

### Best Lightweight Options

| Model | Size | Speed | Accuracy | Use Case |
|-------|------|-------|----------|----------|
| **spaCy `en_core_web_sm`** | 12MB | Fast | Good | Default choice |
| **dslim/distilbert-NER** | 67MB | Fast | 91% F1 | If transformers needed |
| **bigcode/starpii** | ~150MB | Medium | Good | Code-focused PII |
| **Piiranha v1** | 280MB | Medium | 98.27% | Multi-language |

### Recommendation: Start with spaCy Small

```python
# Instead of en_core_web_lg (741MB), use:
spacy_model = "en_core_web_sm"  # 12MB, 10x faster load
```

For most use cases, the accuracy difference is negligible for PII detection.

---

## Simplified Dependency Stack

### Minimal Install (Tier 1 only)
```
# requirements-minimal.txt
mitmproxy>=9.0.0
pyyaml>=6.0.0
python-dotenv>=1.0.0
```

### Recommended Install (Tier 1 + 2)
```
# requirements.txt
mitmproxy>=9.0.0
spacy>=3.5.0
presidio-analyzer>=2.2.0
presidio-anonymizer>=2.2.0
pyyaml>=6.0.0
python-dotenv>=1.0.0

# Post-install: python -m spacy download en_core_web_sm
```

### Full Install (All tiers)
```
# requirements-full.txt (add to above)
transformers>=4.30.0
torch>=2.0.0  # Or torch-cpu for smaller footprint
```

---

## KISS Admin Interface

### Simple Web Dashboard Concept

```
┌─────────────────────────────────────────────────────────┐
│  PrivateAI Dashboard                          [Status: ●]│
├─────────────────────────────────────────────────────────┤
│                                                         │
│  DETECTION LEVEL: [●] Basic  [○] Smart  [○] Advanced   │
│                                                         │
│  ┌─ Quick Stats ──────────────────────────────────────┐│
│  │  Today: 1,234 requests │ 89 PII items redacted     ││
│  └────────────────────────────────────────────────────┘│
│                                                         │
│  ┌─ Custom Terms (click to edit) ─────────────────────┐│
│  │  Organizations: SentinelOne, Acme Corp [+ Add]     ││
│  │  People: John Smith, Jane Doe [+ Add]              ││
│  │  Domains: internal.company.com [+ Add]             ││
│  └────────────────────────────────────────────────────┘│
│                                                         │
│  ┌─ Recent Detections ────────────────────────────────┐│
│  │  EMAIL      john@acme.com → user_1@example.com     ││
│  │  ORG        SentinelOne → CyberGuardian            ││
│  │  API_KEY    sk_live_xxx → [REDACTED]               ││
│  └────────────────────────────────────────────────────┘│
│                                                         │
└─────────────────────────────────────────────────────────┘
```

---

## Trust & Transparency Features

### 1. Audit Log (Simple JSON)
```json
{
  "timestamp": "2025-12-02T10:30:00Z",
  "action": "redact",
  "entity_type": "EMAIL",
  "confidence": 0.99,
  "method": "regex",
  "hash": "a1b2c3..."
}
```

### 2. One-Click Export
- Export all mappings
- Export detection rules
- Export audit logs

### 3. Test Mode
```bash
# Dry-run mode - shows what WOULD be redacted without actually proxying
privateai --test "My email is john@acme.com and I work at SentinelOne"

# Output:
# Detected: EMAIL (john@acme.com) → user_1@example.com [confidence: 0.99]
# Detected: ORG (SentinelOne) → CyberGuardian [confidence: 0.85]
```

---

## Setup Simplification

### One-Command Install
```bash
# Install script
curl -sSL https://privateai.local/install.sh | bash

# Or pip
pip install privateai
privateai init  # Creates config with sensible defaults
privateai start
```

### Docker (Simplest)
```bash
docker run -d -p 8080:8080 \
  -v ./config:/app/config \
  privateai/privateai:latest
```

---

## Summary: The KISS Checklist

| Principle | Implementation |
|-----------|----------------|
| **Easy to Set Up** | One command install, sensible defaults, Docker option |
| **Easy to Admin** | YAML config, simple web UI, manual entry for custom terms |
| **Easy to Use** | Just point proxy at port 8080, it works |
| **Easy to Trust** | Audit logs, test mode, transparent operation, local-only |

### Immediate Actions:

1. **Create tiered dependency system** - minimal/recommended/full
2. **Add `custom_entities.yaml`** - for manual company names, terms
3. **Switch default to `en_core_web_sm`** - 60x smaller, fast enough
4. **Make transformers optional** - remove from core requirements
5. **Simplify config** - single YAML file with clear options
6. **Add test CLI mode** - `privateai test "text here"`
7. **Streamline web UI** - one page, three sections

---

## Sources

- [Piiranha Model - 98.27% accuracy, MIT license](https://www.marktechpost.com/2024/09/14/piiranha-v1-released-a-280m-small-encoder-open-model-for-pii-detection-with-98-27-token-detection-accuracy-supporting-6-languages-and-17-pii-types-released-under-mit-license/)
- [dslim/bert-base-NER - 91% F1 score](https://huggingface.co/dslim/bert-base-NER)
- [dslim/distilbert-NER - Lightweight alternative](https://huggingface.co/dslim/distilbert-NER)
- [bigcode/starpii - Code-focused PII detection](https://huggingface.co/bigcode/starpii)
- [Presidio Best Practices](https://microsoft.github.io/presidio/analyzer/developing_recognizers/)
- [Presidio Custom Recognizers Tutorial](https://microsoft.github.io/presidio/analyzer/adding_recognizers/)
- [GLiNER - Flexible NER with spaCy integration](https://github.com/MarcusLoppe/GLiNER_trainer)
