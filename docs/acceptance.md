# Приёмка и трассировка

Проверки выполняются на настоящем PostgreSQL, в изолированных схемах. Код тестов: [складской сервис](../tests/test_service.py), [HTTP API](../tests/test_api.py), [браузерный сценарий](../scripts/browser_smoke.py), [нагрузка и планы](performance/README.md).

| Требование | Приёмочная проверка | Автоматическая проверка / ограничение |
| --- | --- | --- |
| FR-01 | Два склада, ячейки, SKU, партии и слои фактической приёмки | seed, test_full_order_and_partial_shipment; справочники поставляются через seed, интерфейс администрирования не входит в эту итерацию |
| FR-02 | Один внешний номер, отклонение дубля/другого тела команды | test_command_contract_and_idempotency, уникальный ключ документа |
| FR-03 | 7 из 10, закрытие с недостачей; излишек только по решению руководителя | test_partial_receipt_close_with_shortage, test_excess_requires_supervisor_and_reason; блокировка отдельным движением |
| FR-04 | Приёмка → хранение, возраст слоя и суммарный остаток сохранены | test_full_order_and_partial_shipment |
| FR-05 | On hand, available, reserved, blocked, in transit разделены | test_full_order_and_partial_shipment, test_transfer_partial_and_loss, test_block_and_unblock |
| FR-06 | Регистрация заказа, повтор того же ключа не создаёт дубликат | test_command_contract_and_idempotency |
| FR-07 | FEFO/FIFO; просроченная партия не выделяется | test_fefo_and_fifo_excludes_expired |
| FR-08 | Одна строка отсутствует; ни одна строка не резервируется | test_all_or_nothing_multiline |
| FR-09 | Два заказа по 7 на 10; 20 клиентов по 1 на 10 | test_two_seven_unit_orders, test_twenty_concurrent_reservations_cannot_oversell |
| FR-10 | Резерв и физический товар переносятся в зону отгрузки | test_full_order_and_partial_shipment, browser_smoke |
| FR-11 | 4 из 7, остаток резерва 3, завершение после второй партии | test_full_order_and_partial_shipment |
| FR-12 | Собранный товар возвращается отдельной командой до отмены | test_return_before_cancellation |
| FR-13 | Свободный остаток перемещается; зарезервированный не похищается | test_internal_movement_only_free_and_same_layer |
| FR-14 | Резерв для межскладской передачи из источника | test_transfer_partial_and_loss |
| FR-15 | Передано 10, принято 8, в пути 2; права получателя | test_transfer_partial_and_loss |
| FR-16 | Руководитель подтверждает списание 2 в пути с причиной | test_transfer_partial_and_loss |
| FR-17 | Пересчёт блокирует движения/резервы; ожидаемое количество скрыто | test_count_freeze_roles_and_reconcile_reservation, test_blind_count_and_reconcile |
| FR-18 | Излишек; недостача ниже активного резерва; запрет собственного утверждения | test_count_unrecorded_surplus, test_count_freeze_roles_and_reconcile_reservation, test_count_cannot_approve_own_count |
| FR-19 | Блокировка/разблокировка; явное снятие конфликтующих резервов при браке | test_block_and_unblock, test_block_reserved_requires_explicit_resolution |
| FR-20 | Журнал неизменяем, проекция восстанавливается из проводок | test_physical_journal_append_only_and_sql_check, all_consistent |
| FR-21 | Два одинаковых concurrent POST; другой payload с тем же ключом отклонён | test_idempotent_concurrent_request_and_conflict, test_command_contract_and_idempotency |
| FR-22 | Фильтры и пагинация списков документов | test_document_pagination_and_scope, browser_smoke |
| FR-23 | Действия на чужом складе, неверная роль, собственное утверждение отклонены | test_bad_role_and_invalid_data, test_auth_and_guard, test_count_cannot_approve_own_count, test_transfer_partial_and_loss |
| FR-24 | Три сверки дают 0 при согласованном журнале | all_consistent, test_blind_count_and_reconcile, test_detect_projection_discrepancy, benchmark |
| FR-25 | Внутреннее перемещение не считается внешней отгрузкой | test_report_distinguishes_movement_from_sales |
| NFR-01 | Сбой между изменением проекции и журналом приводит к rollback | test_rollback_after_projection_change |
| NFR-02 | Параллельные команды не превышают запас; дубль не списывает товар повторно | test_twenty_concurrent_reservations_cannot_oversell, test_idempotent_concurrent_request_and_conflict |
| NFR-03 | p95 чтения и резервирования | docs/performance, фактический синтетический прогон 20 клиентов |
| NFR-04 | Типизированные тела, ограничение запроса, bound-параметры, серверные права | test_auth_and_guard, test_command_contract_and_idempotency, test_origin_and_body_limit |
| NFR-05 | Планы до/после и аргументация индексов | docs/performance |
| NFR-06 | Резервная копия и импорт на отдельной БД | шаг restore-check в CI; результат подтверждается только зелёным запуском |
| NFR-07 | Сквозная связь команда → операция → документ → проводка | схема FK, test_rollback_after_projection_change, test_physical_journal_append_only_and_sql_check |

Ограничения интерпретации: синтетические данные, локальная сеть, одна компания, целые единицы, один SKU на строку документа. Промышленное управление справочниками, сканирование, многоскладские заявки и автоматическая приоритизация конфликтов не реализованы. Отчёт агрегирует количество по одному SKU и не суммирует разные единицы измерения.
