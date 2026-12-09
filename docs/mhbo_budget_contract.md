# Бюджет MHBO-W

Уточнення 3Г: звичайний guard ініціалізації посилено з Einit<Emax до 2Einit≤Emax. Спільну логіку _EvaluationSession винесено в evaluation_session.EvaluationSession зі сумісною обгорткою M0. Решта бюджетної семантики нижче збережена.

Один caller-owned SearchBudget проходить каталогізацію, підготовку контексту, EVAL, D0, TIMING, VALIDATE, repair та workers. SearchLimits/DecoderLimits 3Б не переписані. Конструктор M0 не створює іншого бюджету. Кешу немає.

EVAL списує тільки `planning.evaluation.evaluate`. `_EvaluationSession` не списує його повторно: обгортає виклик, записує результат і пропонує VALID еліті. Для bounded_repair додано сумісний необов’язковий keyword callback `on_evaluation(genotype, result)`, що викликається після кожного фактично оплаченого EVAL. Пошук, порядок repair і Rmax не змінені.

| Межа | Область |
|---|---|
| SearchLimits.evals | Увесь пошук, включно з повторними генотипами та repair |
| Einit | Усі seed/random та їх repair у початковій популяції |
| Efill | Усі refill та їх repair одного польоту |
| Lw | Обидві сім’ї workers одного допустимого нащадка; repair відсутній |
| Rmax | Кількість однокрокових repair-проб від початкового невдалого X |
| DecoderLimits | Локальні межі одного повного D0 поверх глобальних |
| checks/labels/alternatives/reservations/live_labels/deadline | Спільні технічні межі 3Б |

Нульовий локальний Einit/Efill/Lw/Rmax вимикає відповідну роботу. Вичерпання Einit/Efill під час repair завершує тільки цю фазу; загальні межі не поповнюються. Інші SEARCH_LIMIT зупиняють поточну оптимізацію зі збереженням еліти. Якщо EVAL було заборонено до списання, запис фактичного оцінювання не додається, але termination/interruption фіксує відмову. При дозволеному EVAL і перерваному D0 він належить cut.

Зберігається `evals = misses = valid + fail + cut`, hits=0. Витрати каталогізації й початкового context replay входять до checks/time/validations, але не є EVAL. Алгоритмічні counters: flights, encounters, accepted_drones, broods, mutation_attempts, mutation_only, worker_improvements, queen_replacements, repeated_genotypes, init_evals, refill_evals, worker_evals. `broods` означає сформовані пропозиції до EVAL; останню може зупинити бюджет до списання. Лічильники алгоритму не є новими кредитами.

Для звичайної конфігурації перевіряється Emax≥4Pmax і 2Einit≤Emax. `boundary_test=true` явно дозволяє спеціальні менші бюджети. Перевірка Emax не гарантує достатності checks/labels для повного mating-циклу; фактичний залишок після ініціалізації наведено в diagnostics. Якщо переданий бюджет уже витрачався, його поточний залишок не збільшується.

Wall-clock перевіряється кооперативно перед зустрічами, операторами й усередині декодера. Сортування, хешування та матеріалізація скінченних сусідів не є hard real-time операціями. Швидкість/енергія матки безрозмірні та не означають фізичний час AMR.

Timings є вкладеними: mhbo включає initialization/refill/workers/EVAL, EVAL включає D0. Recombination містить crossover+mutation; mating_flight — RNG/відбір без D0. `eval` вимірює прямі запити оптимізатора; repair має окремий час, його D0 залишається в загальному d0. Для repair-рядків evaluations.seconds=null; це відсутнє окреме вимірювання, а не нульова вартість. Жодні вкладені секунди не слід сумувати як неперетинні фази.

Bmem лімітує живі часові позначки, не всю RAM. Популяція обмежена Pmax; журнал оцінювань/seen/історія еліти — Emax; журнал польотів — Gmax і Pmax; worker-околи — скінченним каталогом та n². Пам’ять процесу вимірюється окремо. Оптимальні caps не встановлені.
