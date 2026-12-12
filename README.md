# Harness агента: динамические скиллы + Context Compaction

Тестовое задание Senior AI/ML Engineer. Исходный минимальный agent loop (`baseline/agent_original.py`, один инструмент
`bash`) доработан двумя механизмами, а эффект измерен воспроизводимым бенчмарком.

> **Результаты двух видов, их нельзя смешивать.**
> 1. **Mock-LLM** (основной бенчмарк, 2 сценария, 3 размера контекста, режимы ORIG/A/B/C/D/E): детерминированная модель-заглушка,
>    принимающая решения только по контексту. Токены считаются локально (`tiktoken`). Это проверка **механики** harness
>    (подгрузка скиллов, compaction, инварианты, ошибки), а не качества реальной модели.
> 2. **Реальный запуск DeepSeek** (режимы A и D, сценарий `release_audit`, окно 32768): токены из `usage` ответов API.
>    Режим D использовал **на 33.2% меньше total tokens**, чем A (84270 против 126077), оба прогона успешны.
>    **Context Compaction в этом прогоне не срабатывал** (контекст не достиг порога 70%), поэтому на реальной модели он
>    **не проверен**. Один прогон на режим, один seed: это не статистическая оценка.

## Что внутри

- **Dynamic Skills.** В системном промпте только каталог (`имя: описание`). Модель вызывает `search_skills(query)` и
  `load_skill(name)`, тело скилла приходит результатом инструмента. Новый скилл — папка `skills/<name>/SKILL.md`, код менять не нужно.
- **Context Compaction.** Срабатывает по порогу доли окна, не на каждом шаге. Сжимается только середина истории в реестр
  фактов и шагов. System prompt, первое сообщение пользователя и недавний хвост сохраняются, тела скиллов выбрасываются
  (скилл загружается заново). Есть защита от повторного compaction и проверка инварианта tool_call/tool.
- **Ошибки и безопасность.** Маршрутизация ошибок между моделью и harness, retry/backoff (с `Retry-After`), остановка при
  ошибке авторизации, таймаут с убийством дерева процессов, ограниченный захват вывода, окружение без секретов,
  детектор повторяющихся неудачных вызовов. `bash` **не является sandbox** (см. FINAL_REPORT.md).
- **LLM-клиент.** OpenAI-совместимый `chat/completions` (проверен на DeepSeek): tool calling, `usage` включая `cached_tokens`.
  Архитектура синхронная, асинхронности нет.
- **Бенчмарк.** Два независимых сценария (release audit и warehouse), по 28 навыков из шаблона, три размера контекста.

## Установка (чистый клон)

Нужен Python 3 (проверено на 3.13.2, Windows 11 + Git Bash; другие версии и ОС не проверялись) и `git`.

```bash
git clone https://github.com/Magor510/dynamic-agent-harness.git ml-test-task
cd ml-test-task
python -m venv .venv
source .venv/bin/activate            # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt      # requests, tiktoken, pytest
```

`tiktoken` скачивает словарь `cl100k_base` при первом использовании (нужна сеть). Без него подсчёт идёт по оценке `chars/4`,
и в результатах это помечено (`token_sources`). Остальной код сети не требует.

## Запуск без API-ключа (mock)

```bash
python -m pytest                  # все тесты, около 3-4 минут
python run_bench.py               # весь mock-бенчмарк (2 сценария + стресс), около 2 минут
python run_bench.py --scenario release_audit    # только основной сценарий
python run_bench.py --scenario warehouse        # только независимый сценарий
python -m bench.make_reports      # пересобрать TEST_REPORT.md и таблицы FINAL_REPORT.md из results/
python -m bench.skill_gen         # пересоздать skills/ и skills_independent/ из шаблона
```

Тесты **не требуют API-ключа и не обращаются к сети**: любое соединение, кроме loopback, в тестах запрещено (`tests/conftest.py`),
а `.env` из корня проекта в тестах не читается. Тест `test_the_value_of_a_configured_api_key_is_not_stored_in_any_repository_file`
выполняется только при заданном `LLM_API_KEY` и иначе пропускается.

Результаты `run_bench.py` в `results/`: `benchmark.*` (release_audit), `independent.*` (warehouse), `independent_stress.*`,
каждый в `.json`, `.csv` и `.md`. `independent_first_run.json` — сырой результат первого запуска независимого сценария до
исправлений (не перезаписывается). `real_*.*` — реальные прогоны (см. ниже), mock-прогоны их не затрагивают.

### Режимы

| Режим | Описание |
|---|---|
| **ORIG** | Original Baseline: `baseline/agent_original.py` без изменений, все скиллы в системном промпте |
| **A** | Новый harness, Dynamic Skills и Compaction выключены (все скиллы в промпте) |
| **B** | Только Dynamic Skills |
| **C** | Только Compaction (все скиллы в промпте) |
| **D** | Dynamic Skills + Compaction |
| **E** | Эксперимент: как D, но compaction намеренно теряет факты |

### Размеры контекста (mock-бенчмарк)

Одно правило для каждого сценария по измеренному пику контекста режима A в широком окне (`P_A`):
`wide = 131072`, `medium = ceil(P_A / 1024) * 1024` (A «впритык» помещается), `tight = floor(0.75 * medium / 256) * 256`.
Для release_audit: 10752 / 14336 / 131072. Для warehouse: 6912 / 9216 / 131072. Тест пересчитывает пик и проверяет константы.
Окна масштабированы под длину сценариев, а не равны реальным окнам моделей.

## Реальный API (DeepSeek и любой OpenAI-совместимый endpoint)

Нужны три переменные: `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`. Ключ вводится **локально**, его нельзя писать в файлы
под контролем git, отчёты и чаты.

**Вариант 1. Файл `.env`** (читается только `run_bench.py --real`, только переменные `LLM_*`, уже заданные в окружении
не перезаписываются, значения не печатаются):

```bash
cp .env.example .env        # Windows: copy .env.example .env
# откройте .env и подставьте свои значения; файл .env исключён из git (.gitignore)
```

`.env.example` содержит только шаблон: `LLM_BASE_URL=https://api.deepseek.com`, `LLM_API_KEY=replace-with-your-api-key`,
`LLM_MODEL=deepseek-chat`. Имя модели у провайдера может отличаться, в записанном прогоне использовалось `deepseek-flash`.

**Вариант 2. Переменные окружения без файла.** PowerShell:

```powershell
$env:LLM_BASE_URL = "https://api.deepseek.com"
$env:LLM_MODEL    = "<имя-модели>"
$secure = Read-Host "LLM_API_KEY" -AsSecureString          # ввод не отображается и не попадает в историю
$env:LLM_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
```

bash: `export LLM_BASE_URL=... LLM_MODEL=...; read -rs LLM_API_KEY && export LLM_API_KEY`.

**Запуск** (платный: расходует токены вашего аккаунта):

```bash
python run_bench.py --real --real-window 32768                      # режимы A и D, сценарий release_audit
python run_bench.py --real --real-window 16384 --scenario warehouse  # другой сценарий / другое окно
```

- Запускаются режимы **A и D** на одном сценарии с одинаковыми моделью, параметрами (`temperature 0.1`, `max_tokens 4096`,
  таймаут запроса 120 с, до 3 повторов), данными и чекером.
- `--real-window` — размер окна, от которого считается порог compaction (70%). Чтобы compaction реально проявился, выберите
  значение, при котором контекст его достигнет (в записанном прогоне пик контекста был 11593 токенов при окне 32768, то есть
  ниже порога 22938). Само переполнение определяет сервер.
- Метрики берутся из `usage` ответов API: `prompt_tokens`, `completion_tokens`, `total_tokens`, `cached_tokens`
  (`prompt_tokens_details.cached_tokens`, при отсутствии: `prompt_cache_hit_tokens`), плюс число запросов, ошибки, latency
  и успех по чекеру. Результат: `results/real_<время>.json|csv|md`, отдельно от mock.
- Без настроек команда ничего не запускает, печатает `Real benchmark NOT run: missing environment variables ...` и возвращает код 2.
- **Предупреждение:** на реальной модели агент выполняет shell-команды на вашей машине во временной папке. Это не sandbox:
  запускайте в контейнере или VM.
- Не проверено: режим thinking/reasoner DeepSeek (поле `reasoning_content` клиентом не возвращается обратно), другие провайдеры.

### Что показал записанный реальный запуск

`results/real_20261212_175010.*`: модель `deepseek-flash`, сценарий `release_audit`, окно 32768, seed 7.

| Режим | Успех | Запросов LLM | Input | Output | Total | Cached tokens (API) | Skills | Compaction |
|---|---|---|---|---|---|---|---|---|
| A | да | 14 | 123262 | 2815 | 126077 | 112640 | 0 | 0 |
| D | да | 16 | 82001 | 2269 | 84270 | 73728 | 3 | 0 |

Экономия total tokens D против A: **33.2%** (по `usage` API). Цена: +2 запроса. Поле `cached_tokens` провайдер вернул, но
колонка `cacheable` в таблицах результатов — это **локальная оценка** стабильности префикса, а не cache hit. В D зафиксировано
4 ошибки инструментов против 2 в A: транскрипты прогона не сохранялись, причину лишних двух ошибок установить нельзя
(задача при этом выполнена и подтверждена чекером).

## Использование как библиотеки

```python
from pathlib import Path
from harness.agent import Agent, AgentConfig
from harness.compaction import CompactionConfig
from harness.llm import OpenAIClient
from harness.skills import SkillRegistry

agent = Agent(OpenAIClient.from_env(), Path("workdir"), SkillRegistry.from_dir(Path("skills")),
              AgentConfig(skills_mode="lazy", compaction=CompactionConfig(context_limit=128_000)))
result = agent.run("your task")
print(result.status, result.final_message, result.metrics.summary())
```

## Документы

`FINAL_REPORT.md` (итоги, сравнение режимов, mock и DeepSeek отдельно, ответы на два вопроса), `TEST_REPORT.md` (сгенерирован из
реального вывода pytest), `PLAN.md` (план и статус), `AGENTS.md` (правила для агентов), `SESSION_LOG.md` (журнал разработки).
