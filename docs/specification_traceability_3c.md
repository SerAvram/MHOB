# Відповідність коду специфікації — етап 3В

Основа: повний код 3Б 0.2.0, його README/TEST_REPORT/PROFILE_REPORT/OPEN_ISSUES та контракти декодера, каталогів і бюджетів. Прочитано незалежний `stage3b_independent_review_20261013.md`: підтвердження 182 тестів; зауваження щодо вартості TIMING, єдиного каталогу/бюджету, старих output-артефактів та відсутності виконавчого допуску.

Математична основа — mhbo_normative_algorithm_contract.md, chapter2_final.md, реєстри позначень/параметрів і consistency audit інтегрованого пакета 2В. Актуальний `Звіт_з_уточненнями_DABC_жовті_правки.docx` звірено за підрозділом 2.4.2 та ролями M0/MP/MPH і контролів. У ньому скорочена нумерація: наприклад, Tref (2.26), mating (2.27), узагальнений алгоритм 2.2; у деталізованому 2В — (2.39), (2.40), алгоритм 2.3. Код використовує зміст детального контракту, а не механічне зіставлення номерів.

| Правило 2В / завдання 3В | Реалізація | Перевірка |
|---|---|---|
| X=(κ,π), один контекст; (2.37) | Individual, check_genotype, verify_catalogs | Структурні тести, stale-каталог, immutable snapshot |
| Три детерміновані seeds, warm hint, RNG | deterministic_seeds, project_incumbent, random_genotype | Порядок/проєкція, duplicates paid, seed replay |
| Einit і неповна популяція | initialization scope, unique_individuals | Нуль/одна/недостатня популяція, repair усередині Einit |
| JT/JL і строгий відбір (2.38) | Individual.quality, better, replace_queen | Рівність не замінює матку; різні контексти заборонено |
| Tref (2.39) | reference_time | Вільна доставка, закріплена доставка, elapsed/release, feasibility-only |
| Mating (2.40)–(2.42) | mating_probability, mating_flight | Контрольні p, енергія, швидкість, Smax, rejection, no repeated drone |
| Кросовер (2.43)–(2.44) | recombine, crossover | Приклад 5 роботів; вичерпний oracle 3 ID; всі ранги фрагментів |
| Мутація (2.45) | mutate, insert | route/swap/insert, pm=0/1, forced/no operator |
| Workers (2.46)–(2.47) | improve_workers | First-improvement, ties, Lw, no repair, реальні Wroute/Worder |
| Еліта (2.48) | EliteArchive.offer | Строга монотонність, проміжне поліпшення перед LIMIT |
| Survivors + refill | select_survivors, цикл refill | ceil((Pmax−1)/2), унікальність, нова матка після refill |
| EVAL (2.49), єдиний бюджет | _EvaluationSession, SearchBudget.scope, callback repair | Точні EVAL, fail/cut, Einit/Efill/Rmax/Lw, deadline |
| Алгоритм 2.3 | optimize_mhbo_w | Повні реальні польоти, сперматека, потомство, workers, еліта |
| Незалежний VALIDATE | Незмінні evaluate/D0/VALIDATE 3Б | Всі 182 регресійні тести; повторна валідація M0-планів |
| Аудит 3Б: старий output | optimization.cli.run + status sidecar | Невдача після успіху не позначає старий файл результатом нового run_id |
| Межа поточного етапу | model_best, execution_checked=false | Відсутні DAG/COMMITTED/імітація commit |

Навчальні `reference` та `generated` каталоги не злиті; κ використовується тільки з власним catalog_id. Алгоритми D0/TIMING/VALIDATE, жорсткі ресурси, locked prefix, кінцева зайнятість і математичний критерій не змінені.

Контрольні алгоритми D-ABC/RS/GA та прогнозні MP/MPH залишаються майбутніми компонентами. Жоден тест чи профіль не є твердженням про перевагу MHBO над ними.
