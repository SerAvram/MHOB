# Відповідність реалізації специфікації

## Джерела й пріоритет

Використано актуальні надані `Розділ 2.docx`, `Розділ 1.docx`, `Розділ 3.docx` та раніше підготовлений інтегрований пакет `mhbo_thesis_stage2_final.zip` із нормативними контрактами. Актуальний розділ 2 має структуру 2.1–2.6; нумерація частини формул відрізняється від інтеграційної версії 2В (2.1–2.8). Таблиця нижче посилається насамперед на актуальну рубрикацію; номери старої версії вказано явно.

Нормативні супровідні документи 2В: `mhbo_normative_algorithm_contract.md`, `execution_candidate_and_commit_contract.md`, `mathematical_notation_register_final.md`, `experiment_parameter_register.md`, `ga_baseline_contract.md`, `chapter2_final_consistency_audit.md`. Їх не модифіковано. Старі автономні пакети 2А/2Б не потрібні для виконання програми; підтверджений приклад перенесено з числового розкладу в актуальному розділі 2 та його повного попереднього розрахунку, збереженого під час підготовки 2В.

| Положення | Джерело | Реалізація | Перевірка |
|---|---|---|---|
| G=(V,E), орієнтовані прямі ребра | Актуальний 2.3.1 | domain.graph; validation.model | wrong direction, bad geometry, width |
| Запит, release, сервіс, фіксоване призначення | 2.1, (2.1), 2.3.2 | domain.tasks/snapshots; replay сервісу | pickup/delivery order, future request, duplicate pickup |
| JT/JL, без штрафного fitness | 2.1, (2.2)–(2.4) | PlanMetrics; лише VALID | exact 62/5 seconds, 18m; invalid metrics=None |
| Кінематика й ширина | 2.3.1, (2.6)–(2.9) | travel_profile, turn_profile | 4m→5s, 2m→3s, triangular boundary, turn |
| QΔt та розтягування профілю | 2.3.1, (2.10) | TimeBase, MotionProfile.sample | exact fractions, no float time, continuity |
| Порядок сервіс–поворот–очікування–проїзд | 2.3.2, (2.11)–(2.14) | validator replay | gap, turn, zero services, remaining service |
| Ior, capacity, Γ | 2.3.2, (2.15)–(2.17) | TimeInterval, reservations, conflicts | half-open, guards, multiple owners, incompatible maneuvers |
| Консервативне покриття кінців ребра | Нормативний контракт 2В, ресурсна конвенція та повний 3-robot приклад | MOVE резервує edge + source + target | номінальні B2=[10,100), P2=[70,∞) ticks |
| Locked prefix | 2.3.2, (2.18); 2В 2.3.4 | LockedPrefix, BoundaryState, actual replay | moving prefix, service midpoint, prefix end, changed prefix |
| Вихідний буфер | 2.3.2; 2В D0/VALIDATE | zone traversal + rebuilt vertex/move resources | missing buffer, blocked buffer, no waiting inside |
| Стоянка після доставки | 2.3.2, (2.19) | кінцевий PARK з end=None | return beyond TH, late external occupancy, return-only |
| X=(κ,π), часовий фенотип | 2.4.1, (2.21) | Genotype metadata + окремий FleetTemporalPlan | permutation/ID checks; catalog decoding deferred |
| Незалежний VALIDATE | 2.3.2; нормативний контракт 2В | validation.validator | forged VALID field rejected; invalid plans do not obtain metrics |
| VALID ≠ DAG_ADMISSIBLE ≠ COMMITTED | 2.2.1–2.2.2; execution contract 2В | результат тільки модельний VALID | наступні статуси не видаються ядром |
| Бюджетне переривання ≠ невдача | 2В нормативний контракт/реєстр параметрів | ValidationBudget, SEARCH_LIMIT | check/reservation/deadline exhaustion |
| Спільні фізичні правила методів | 2.6 і 3.1–3.4 | домен незалежний від алгоритму | жодного optimizer-specific коду в validator |
| Незмінний snapshot | 3.2.1 | frozen+slots+tuple, строгий codec | mutation rejection, equality before/after |
| Відтворювані сценарії | 3.1.1, 3.5.3 | schema_version=1, explicit JSON schedules | round trip, deterministic repeat, CLI |

## Відкладені, а не імітовані процедури

Генератор каталогів, TIMING/D0, DP, bounded repair, повний цикл MHBO, Wroute/Worder/Wzone, B/RS/GA, архів виконуваних кандидатів, DAG-фільтр, гістерезис, READY/CAS/ACTIVATE/ACK/GRANT, дискретно-подієвий симулятор та експериментальний рушій не реалізовані. У пакеті немає класів-пустушок, які повертають удаваний успіх для цих етапів.

## Узгодження змінених документів

Актуальні розділи 2 і 3 додають RS; старий GA-контракт 2В перелічує B/M0/MP/MPH/GA без RS. Реалізація доменної моделі не залежить від цього переліку. Мінімальне рішення — вважати RS додатковим майбутнім споживачем того самого D0/VALIDATE; його пошук не реалізовано й нових фізичних правил не введено.

У новій редакції числовий приклад скорочено до опису й таблиці, але часові значення збережено. JSON відтворює саме ці значення, а просторовий фрагмент та консервативні endpoint-резерви уточнено за повною інтегрованою моделлю. Жодних спеціальних умов для ID 1/2/3 або відповідей 12,4/18 у валідаторі немає.
