# Доповнення етапу 3Г

Нові abc.py/abc_config.py/abc_colony.py/abc_operators.py/abc_results.py реалізують D-ABC. Спільна evaluation_session.py обслуговує платні EVAL та еліту обох оптимізаторів. M0 зберігає сумісну обгортку; CLI використовує один механізм атомарних артефактів для M0/D-ABC. Детальні актуальні контракти — docs/dabc_algorithm.md і docs/mhbo_vs_abc_contract.md. Нижче збережено опис попередніх шарів.

# Доповнення архітектури 3В

Новий пакет optimization залежить від стабільного planning API 3Б. Він не виконує власної ресурсної перевірки: кожен кандидат → evaluate → D0 → незалежний VALIDATE. Еліта зберігає immutable Individual; snapshot/catalogs не мутуються. CLI M0 є окремою межею артефактів із run_id/status sidecar. Детальна фактична схема — docs/mhbo_algorithm.md.

Наведений нижче опис ядра 3Б збережено для спадкоємності; MHBO-W уже реалізовано, решта згаданих майбутніх компонентів залишається поза поточним етапом.

# Фактична архітектура: ядро 3А та планування 3Б

## Межі

Пакет підтримує незалежну перевірку явного повного плану та окреме побудування через B/D0. VALIDATE не викликає optimizer, repair чи планувальник. Нові файли `*.B.plan.json` і `*.D0.plan.json` створені алгоритмічно; первинний `*.valid.plan.json` залишається явним еталоном 3А. Команд фізичним AMR, симулятора та мережевих сервісів немає.

| Модуль | Реальна відповідальність |
|---|---|
| `domain.graph` | Vertex, орієнтований Edge, WarehouseGraph; координати, довжини, напрямки |
| `domain.robots` | RobotSpecification, RobotState, BoundaryState, фази місії та режими руху |
| `domain.tasks` | TransportTask: станції, release, сервіс, маса |
| `domain.plans` | ResourceOperation, RobotTemporalPlan, FleetTemporalPlan, метадані Genotype |
| `domain.snapshots` | Версійний PlanningSnapshot, Assignment, LockedPrefix |
| `domain.immutable` | Заборона mutable-контейнерів у frozen доменних записах |
| `motion.timebase` | Точне перетворення Decimal/Fraction ↔ цілі кванти |
| `motion.kinematics` | Трикутний/трапецієподібний профіль, поворот, квантування та розтягування |
| `resources.model` | Місткості, прив'язки ребер/вершин, зони, holding, buffers, Γ |
| `resources.intervals` | Напіввідкриті інтервали, перетин, розширення, об'єднання |
| `resources.reservations` | Незмінні записи й persistent ReservationTable |
| `resources.conflicts` | Sweep-перевірка різних власників та незалежна перевірка Γ |
| `validation.model` | Коректність snapshot і структурна повнота ресурсної карти |
| `validation.validator` | Повний replay операцій і незалежне відновлення резервів |
| `validation.results` | Чотири статуси, причини, точні метрики, спільний бюджет |
| `io.schemas` | Строгий JSON schema_version=1, Decimal-рядки, імпорт/експорт |
| `cli` | Аргументи, коди завершення й JSON-відповідь |

## Незалежність перевірки

`validate(snapshot, plan, budget)` не приймає таблицю, побудовану декодером. Для MOVE він сам знаходить ребро, розраховує профіль, визначає ресурси ребра й обох кінців; для інших операцій використовує прив'язку вершини. Потім відновлює захищені інтервали з нормативних запасів карти. Один факт успішного завантаження JSON не означає допустимості плану.

Спільні геометричні й кінематичні примітиви використовуються TIMING: незалежність полягає в повторному отриманні результату з операцій, а не в дублюванні формул у двох несумісних реалізаціях. Дані search-cache, mutation або fitness не використовуються.

Snapshot, граф, карта, плани й таблиці є frozen dataclasses зі slots та вкладеними tuple. `ReservationTable.add` повертає нову таблицю. Єдиний навмисно mutable об'єкт — переданий ValidationBudget: він накопичує витрати, не змінюючи предметний стан. Валідатор створює власні локальні індекси, списки резервів і таблиці фаз.

## Сумісні точки підключення

| Компонент (поточний або наступний) | Сумісна точка підключення |
|---|---|
| Каталоги | WarehouseGraph + RobotSpecification + BoundaryState; результат має власний catalog_version |
| TIMING | TimeBase, travel_profile/turn_profile, TimeInterval, ReservationTable, find_conflicts |
| D0 | Створює FleetTemporalPlan з незмінним префіксом; викликає validate; VALIDATE сам не викликає D0 |
| DP | Створює інший повний план того самого snapshot; VALIDATE і PlanMetrics спільні |
| MHBO-W/P/PH | Genotype містить лише κ і π; каталог і decoder дають фенотип; invalid/limit не мають метрик |
| B, RS, GA | Ті самі типи планів, snapshot і validator; алгоритм не входить до фізичних правил |
| Симулятор | Перетворює виконані події на новий RobotState/PlanningSnapshot; MotionProfile.sample задає номінальний рух |
| Виконавчий протокол | Після VALID окремо перевіряє DAG, версію й актуальний стан; READINESS/CAS/ACK не реалізовані в цьому пакеті |

У 3Б часті запити TIMING використовують локальний Availability-індекс. Незалежний валідатор зберігає прозорий еталон із лінійними пошуками ID та попарним аналізом Γ. Діагностичні вимірювання на 1/3/10 роботах наведено в PROFILE_REPORT_3B.md; висновок про масштабованість великого флоту не робиться.

## Реалізоване розширення 3Б

| Модуль | Відповідальність |
|---|---|
| planning.context | Перевірений незмінний контекст, кінці префіксів, постійні claims, content fingerprint |
| planning.route_search | Дейкстра та повторні пошуки з виключенням ребер |
| planning.catalogs | Повні Route/RouteStep, нормативне сортування, верифікація/імпорт |
| planning.safe_intervals | Event-sweep, місткість різних власників, Γ, локальний індекс доступності |
| planning.timing | Черга повних часових історій фіксованого маршруту |
| planning.decoder_d0 | Пріоритетне резервування, тимчасові holding, rollback, фінальний validate |
| planning.evaluation | EVAL-облік, результат без fitness за невдачі |
| planning.repair | Нерекурсивні одноелементні зміни вихідного X |
| planning.baseline | Автоматичний B та feasibility-only |
| planning.budgets/results | Спільні ліміти, діагностика, статусові структури |
| io.planning / planning.cli | Versioned JSON каталогу/запиту та окремий режим plan |

Потік: scenario → prepare_context → catalog → canonical/explicit X → EVAL → D0 → TIMING → independent VALIDATE → complete plan JSON. Repair повертається до EVAL із новим X та тією самою immutable задачею. У вихідній таблиці D0 немає посилань на змінюваний стан реального флоту.

Локальний Availability-кеш не переживає TIMING. Глобального кешу перевірки snapshot чи EVAL немає. Це зберігає прозорий еталон і дозволяє виміряти повторні витрати перед оптимізацією.
