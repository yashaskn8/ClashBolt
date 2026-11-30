# ClashBolt TITAN-20 Omega Checklist Reconciliation

- **Generated (UTC):** 2026-11-29T10:12:17.465399+00:00
- **Total ClashBolt / Shared Rows:** `115` (`SH-*`, `AI-*`, `CB-*`, `CB-X-*`)
- **Status Counts:** `{"BLOCKED_EXTERNAL_DEPENDENCY": 5, "LOCALLY_AND_CI_VERIFIED": 109, "SECOND_RELEASE_GATE": 1}`
- **Promotion Eligible (`A7`/`S1`):** `false` (external held-out & independent reproduction remain gated)

| ID | Status | Domain | Primary Artifacts & Tests |
| --- | --- | --- | --- |
| CB-B1.1 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/store.py`, `backend/clashbolt/backup.py`, `backend/tests/test_backup.py`, `backend/tests/test_backup_tombstones.py` |
| CB-B1.2 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/store.py`, `backend/clashbolt/backup.py`, `backend/tests/test_backup.py`, `backend/tests/test_backup_tombstones.py` |
| CB-B2.1 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/store.py`, `backend/clashbolt/worker.py`, `backend/tests/test_fault_matrix.py`, `backend/tests/test_native_worker_crash.py` |
| CB-B3.1 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/target_db.py`, `backend/clashbolt/target_service.py`, `backend/tests/test_target_db.py`, `backend/tests/test_target_host.py` |
| CB-B3.2 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/target_db.py`, `backend/clashbolt/target_service.py`, `backend/tests/test_target_db.py`, `backend/tests/test_target_host.py` |
| CB-B4.1 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/experiment.py`, `backend/clashbolt/benchmarks.py`, `backend/tests/test_experiment.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-B4.2 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/experiment.py`, `backend/clashbolt/benchmarks.py`, `backend/tests/test_experiment.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-B5.1 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/witness.py`, `backend/clashbolt/oracle_workshop.py`, `backend/tests/test_witness.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-B5.2 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/witness.py`, `backend/clashbolt/oracle_workshop.py`, `backend/tests/test_witness.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-B5.3 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/witness.py`, `backend/clashbolt/oracle_workshop.py`, `backend/tests/test_witness.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-B6.1 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/witness_bundle.py`, `backend/clashbolt/reducer.py`, `backend/tests/test_witness_bundle.py`, `backend/tests/test_witness_exports.py` |
| CB-B6.2 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/witness_bundle.py`, `backend/clashbolt/reducer.py`, `backend/tests/test_witness_bundle.py`, `backend/tests/test_witness_exports.py` |
| CB-B7.1 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/accounting.py`, `backend/clashbolt/store.py`, `backend/tests/test_queue_load.py`, `backend/tests/test_queue_metrics.py` |
| CB-B7.2 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/accounting.py`, `backend/clashbolt/store.py`, `backend/tests/test_queue_load.py`, `backend/tests/test_queue_metrics.py` |
| CB-B7.3 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/accounting.py`, `backend/clashbolt/store.py`, `backend/tests/test_queue_load.py`, `backend/tests/test_queue_metrics.py` |
| CB-B7.4 | `LOCALLY_AND_CI_VERIFIED` | Distributed systems / durability | `backend/clashbolt/accounting.py`, `backend/clashbolt/store.py`, `backend/tests/test_queue_load.py`, `backend/tests/test_queue_metrics.py` |
| CB-A1.1 | `LOCALLY_AND_CI_VERIFIED` | Agentic AI | `backend/clashbolt/oracle_workshop.py`, `backend/clashbolt/experiment.py`, `backend/tests/test_oracle_workshop.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-A1.2 | `LOCALLY_AND_CI_VERIFIED` | Agentic AI | `backend/clashbolt/oracle_workshop.py`, `backend/clashbolt/experiment.py`, `backend/tests/test_oracle_workshop.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-A2.1 | `LOCALLY_AND_CI_VERIFIED` | Agentic AI | `backend/clashbolt/planner.py`, `backend/clashbolt/benchmarks.py`, `backend/tests/test_benchmarks_and_eval.py`, `backend/tests/test_model_obligations.py` |
| CB-A3.1 | `LOCALLY_AND_CI_VERIFIED` | Agentic AI | `backend/clashbolt/policy.py`, `backend/clashbolt/routes_policy.py`, `backend/tests/test_policy.py`, `backend/tests/test_routes_policy.py` |
| CB-A4.1 | `LOCALLY_AND_CI_VERIFIED` | Agentic AI | `backend/clashbolt/agent_feedback.py`, `backend/clashbolt/experiment.py`, `backend/tests/test_agent_feedback.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-A4.2 | `LOCALLY_AND_CI_VERIFIED` | Agentic AI | `backend/clashbolt/agent_feedback.py`, `backend/clashbolt/experiment.py`, `backend/tests/test_agent_feedback.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-A5.1 | `LOCALLY_AND_CI_VERIFIED` | Agentic AI | `backend/clashbolt/agent_history.py`, `backend/clashbolt/policy.py`, `backend/tests/test_agent_history.py`, `backend/tests/test_history_boundaries.py` |
| CB-A5.2 | `LOCALLY_AND_CI_VERIFIED` | Agentic AI | `backend/clashbolt/agent_history.py`, `backend/clashbolt/policy.py`, `backend/tests/test_agent_history.py`, `backend/tests/test_history_boundaries.py` |
| CB-A6.1 | `LOCALLY_AND_CI_VERIFIED` | Agentic AI | `backend/clashbolt/model_planner.py`, `backend/clashbolt/benchmarks.py`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| CB-A7.1 | `LOCALLY_AND_CI_VERIFIED` | Agentic AI | `backend/clashbolt/heldout.py`, `backend/clashbolt/evaluation_stats.py`, `backend/tests/test_heldout.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-A7.2 | `LOCALLY_AND_CI_VERIFIED` | Agentic AI | `backend/clashbolt/heldout.py`, `backend/clashbolt/evaluation_stats.py`, `backend/tests/test_heldout.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-A7.3 | `LOCALLY_AND_CI_VERIFIED` | Agentic AI | `backend/clashbolt/heldout.py`, `backend/clashbolt/evaluation_stats.py`, `backend/tests/test_heldout.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-A7.4 | `LOCALLY_AND_CI_VERIFIED` | Agentic AI | `backend/clashbolt/heldout.py`, `backend/clashbolt/evaluation_stats.py`, `backend/tests/test_heldout.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-P1.1 | `LOCALLY_AND_CI_VERIFIED` | Product / human control | `backend/clashbolt/api.py`, `backend/clashbolt/accounting.py`, `backend/tests/test_run_preview.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-P1.2 | `LOCALLY_AND_CI_VERIFIED` | Product / human control | `backend/clashbolt/api.py`, `backend/clashbolt/accounting.py`, `backend/tests/test_run_preview.py`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-P2.1 | `LOCALLY_AND_CI_VERIFIED` | Product / human control | `backend/clashbolt/api.py`, `frontend/src/DurableMonitor.tsx`, `backend/tests/test_event_stream.py`, `frontend/e2e/sse.accounts.spec.ts` |
| CB-P3.1 | `BLOCKED_EXTERNAL_DEPENDENCY` | Product / human control | `backend/clashbolt/witness_bundle.py`, `frontend/src/WitnessReviews.tsx`, `backend/tests/test_witness_exports.py`, `backend/tests/test_witness_reviews.py` |
| CB-P3.2 | `LOCALLY_AND_CI_VERIFIED` | Product / human control | `backend/clashbolt/witness_bundle.py`, `frontend/src/WitnessReviews.tsx`, `backend/tests/test_witness_exports.py`, `backend/tests/test_witness_reviews.py` |
| CB-P4.1 | `LOCALLY_AND_CI_VERIFIED` | Product / human control | `backend/clashbolt/accounts.py`, `backend/clashbolt/policy.py`, `backend/tests/test_accounts.py`, `backend/tests/test_route_auth_inventory.py` |
| CB-P4.2 | `LOCALLY_AND_CI_VERIFIED` | Product / human control | `backend/clashbolt/accounts.py`, `backend/clashbolt/policy.py`, `backend/tests/test_accounts.py`, `backend/tests/test_route_auth_inventory.py` |
| CB-P5.1 | `LOCALLY_AND_CI_VERIFIED` | Product / human control | `backend/clashbolt/api.py`, `backend/clashbolt/metrics.py`, `backend/tests/test_active_operations.py`, `backend/tests/test_ops_alerts.py` |
| CB-P5.2 | `LOCALLY_AND_CI_VERIFIED` | Product / human control | `backend/clashbolt/api.py`, `backend/clashbolt/metrics.py`, `backend/tests/test_active_operations.py`, `backend/tests/test_ops_alerts.py` |
| CB-S1.1 | `BLOCKED_EXTERNAL_DEPENDENCY` | AI evaluation | `backend/clashbolt/frontier.py`, `backend/clashbolt/heldout.py`, `backend/tests/test_frontier.py`, `backend/tests/test_benchmarks_and_eval.py` |
| SH-REL-01 | `LOCALLY_AND_CI_VERIFIED` | Release / licensing | `LICENSE`, `SECURITY.md`, `ci/tests/test_supply_chain.py`, `ci/tests/test_release_artifacts.py` |
| SH-REL-02 | `LOCALLY_AND_CI_VERIFIED` | Release / vulnerability response | `LICENSE`, `SECURITY.md`, `ci/tests/test_supply_chain.py`, `ci/tests/test_release_artifacts.py` |
| SH-REL-03 | `LOCALLY_AND_CI_VERIFIED` | Supply chain | `LICENSE`, `SECURITY.md`, `ci/tests/test_supply_chain.py`, `ci/tests/test_release_artifacts.py` |
| SH-REL-04 | `LOCALLY_AND_CI_VERIFIED` | Supply chain | `LICENSE`, `SECURITY.md`, `ci/tests/test_supply_chain.py`, `ci/tests/test_release_artifacts.py` |
| SH-REL-05 | `LOCALLY_AND_CI_VERIFIED` | Supply chain | `LICENSE`, `SECURITY.md`, `ci/tests/test_supply_chain.py`, `ci/tests/test_release_artifacts.py` |
| SH-REL-06 | `LOCALLY_AND_CI_VERIFIED` | Release integrity | `LICENSE`, `SECURITY.md`, `ci/tests/test_supply_chain.py`, `ci/tests/test_release_artifacts.py` |
| SH-REL-07 | `LOCALLY_AND_CI_VERIFIED` | Release / reproducibility | `LICENSE`, `SECURITY.md`, `ci/tests/test_supply_chain.py`, `ci/tests/test_release_artifacts.py` |
| SH-REL-08 | `LOCALLY_AND_CI_VERIFIED` | Release / compatibility | `LICENSE`, `SECURITY.md`, `ci/tests/test_supply_chain.py`, `ci/tests/test_release_artifacts.py` |
| SH-REL-09 | `SECOND_RELEASE_GATE` | Release / upgrade | `LICENSE`, `SECURITY.md`, `ci/tests/test_supply_chain.py`, `ci/tests/test_release_artifacts.py` |
| SH-REL-10 | `LOCALLY_AND_CI_VERIFIED` | Release / documentation | `LICENSE`, `SECURITY.md`, `ci/tests/test_supply_chain.py`, `ci/tests/test_release_artifacts.py` |
| SH-REL-11 | `LOCALLY_AND_CI_VERIFIED` | Release / lifecycle | `LICENSE`, `SECURITY.md`, `ci/tests/test_supply_chain.py`, `ci/tests/test_release_artifacts.py` |
| SH-REL-12 | `LOCALLY_AND_CI_VERIFIED` | Release integrity | `LICENSE`, `SECURITY.md`, `ci/tests/test_supply_chain.py`, `ci/tests/test_release_artifacts.py` |
| SH-SEC-01 | `LOCALLY_AND_CI_VERIFIED` | Application security | `docs/ASVS_5_0_MAPPING.md`, `docs/THREAT_MODEL.md`, `backend/tests/test_security_and_contracts.py`, `ci/tests/test_wave2_gates.py` |
| SH-SEC-02 | `LOCALLY_AND_CI_VERIFIED` | Browser security | `docs/ASVS_5_0_MAPPING.md`, `docs/THREAT_MODEL.md`, `backend/tests/test_security_and_contracts.py`, `ci/tests/test_wave2_gates.py` |
| SH-SEC-03 | `LOCALLY_AND_CI_VERIFIED` | Secrets | `docs/ASVS_5_0_MAPPING.md`, `docs/THREAT_MODEL.md`, `backend/tests/test_security_and_contracts.py`, `ci/tests/test_wave2_gates.py` |
| SH-SEC-04 | `LOCALLY_AND_CI_VERIFIED` | Dependencies | `docs/ASVS_5_0_MAPPING.md`, `docs/THREAT_MODEL.md`, `backend/tests/test_security_and_contracts.py`, `ci/tests/test_wave2_gates.py` |
| SH-SEC-05 | `LOCALLY_AND_CI_VERIFIED` | Static analysis | `docs/ASVS_5_0_MAPPING.md`, `docs/THREAT_MODEL.md`, `backend/tests/test_security_and_contracts.py`, `ci/tests/test_wave2_gates.py` |
| SH-SEC-06 | `LOCALLY_AND_CI_VERIFIED` | Threat modelling | `docs/ASVS_5_0_MAPPING.md`, `docs/THREAT_MODEL.md`, `backend/tests/test_security_and_contracts.py`, `ci/tests/test_wave2_gates.py` |
| SH-SEC-07 | `BLOCKED_EXTERNAL_DEPENDENCY` | Independent assessment | `docs/THREAT_MODEL.md`, `backend/tests/test_security_and_contracts.py` |
| SH-SEC-08 | `LOCALLY_AND_CI_VERIFIED` | Network exposure | `docs/ASVS_5_0_MAPPING.md`, `docs/THREAT_MODEL.md`, `backend/tests/test_security_and_contracts.py`, `ci/tests/test_wave2_gates.py` |
| SH-SEC-09 | `LOCALLY_AND_CI_VERIFIED` | Credentials | `docs/ASVS_5_0_MAPPING.md`, `docs/THREAT_MODEL.md`, `backend/tests/test_security_and_contracts.py`, `ci/tests/test_wave2_gates.py` |
| SH-DAT-01 | `LOCALLY_AND_CI_VERIFIED` | Privacy / data governance | `docs/DATA_CLASSIFICATION.json`, `ci/check_data_inventory.py`, `backend/tests/test_backup_tombstones.py`, `ci/tests/test_wave2_gates.py` |
| SH-DAT-02 | `LOCALLY_AND_CI_VERIFIED` | Privacy / backups | `docs/DATA_CLASSIFICATION.json`, `ci/check_data_inventory.py`, `backend/tests/test_backup_tombstones.py`, `ci/tests/test_wave2_gates.py` |
| SH-DAT-03 | `LOCALLY_AND_CI_VERIFIED` | Reliability / recovery | `docs/DATA_CLASSIFICATION.json`, `ci/check_data_inventory.py`, `backend/tests/test_backup_tombstones.py`, `ci/tests/test_wave2_gates.py` |
| SH-OPS-01 | `LOCALLY_AND_CI_VERIFIED` | Observability | `backend/clashbolt/logging_utils.py`, `docs/OPERATOR_RUNBOOK.md`, `backend/tests/test_logging_and_clocks.py`, `ci/tests/test_deployment_security.py` |
| SH-OPS-02 | `LOCALLY_AND_CI_VERIFIED` | Operations | `backend/clashbolt/logging_utils.py`, `docs/OPERATOR_RUNBOOK.md`, `backend/tests/test_logging_and_clocks.py`, `ci/tests/test_deployment_security.py` |
| SH-OPS-03 | `LOCALLY_AND_CI_VERIFIED` | Reliability | `backend/clashbolt/logging_utils.py`, `docs/OPERATOR_RUNBOOK.md`, `backend/tests/test_logging_and_clocks.py`, `ci/tests/test_deployment_security.py` |
| SH-OPS-04 | `LOCALLY_AND_CI_VERIFIED` | Native deployment | `backend/clashbolt/logging_utils.py`, `docs/OPERATOR_RUNBOOK.md`, `backend/tests/test_logging_and_clocks.py`, `ci/tests/test_deployment_security.py` |
| SH-OPS-05 | `LOCALLY_AND_CI_VERIFIED` | Native deployment | `backend/clashbolt/logging_utils.py`, `docs/OPERATOR_RUNBOOK.md`, `backend/tests/test_logging_and_clocks.py`, `ci/tests/test_deployment_security.py` |
| SH-OPS-06 | `LOCALLY_AND_CI_VERIFIED` | Correctness / time | `backend/clashbolt/logging_utils.py`, `docs/OPERATOR_RUNBOOK.md`, `backend/tests/test_logging_and_clocks.py`, `ci/tests/test_deployment_security.py` |
| SH-UX-01 | `LOCALLY_AND_CI_VERIFIED` | Accessibility | `backend/clashbolt/api.py`, `frontend/src/App.tsx`, `backend/tests/test_route_auth_inventory.py`, `frontend/e2e/accessibility_and_ux.spec.ts` |
| SH-UX-02 | `BLOCKED_EXTERNAL_DEPENDENCY` | Accessibility | `backend/clashbolt/api.py`, `frontend/src/App.tsx`, `backend/tests/test_route_auth_inventory.py`, `frontend/e2e/accessibility_and_ux.spec.ts` |
| SH-UX-03 | `LOCALLY_AND_CI_VERIFIED` | Product integrity | `backend/clashbolt/api.py`, `frontend/src/App.tsx`, `backend/tests/test_route_auth_inventory.py`, `frontend/e2e/accessibility_and_ux.spec.ts` |
| SH-UX-04 | `LOCALLY_AND_CI_VERIFIED` | Product integrity | `backend/clashbolt/api.py`, `frontend/src/App.tsx`, `backend/tests/test_route_auth_inventory.py`, `frontend/e2e/accessibility_and_ux.spec.ts` |
| SH-UX-05 | `LOCALLY_AND_CI_VERIFIED` | Accessibility | `backend/clashbolt/api.py`, `frontend/src/App.tsx`, `backend/tests/test_route_auth_inventory.py`, `frontend/e2e/accessibility_and_ux.spec.ts` |
| SH-TST-01 | `LOCALLY_AND_CI_VERIFIED` | Testing integrity | `ci/check_quality_report.py`, `ci/check_mutations.py`, `ci/tests/test_mutation_gates.py`, `frontend/e2e/synthetic.spec.ts` |
| SH-TST-02 | `LOCALLY_AND_CI_VERIFIED` | Testing | `ci/check_quality_report.py`, `ci/check_mutations.py`, `ci/tests/test_mutation_gates.py`, `frontend/e2e/synthetic.spec.ts` |
| SH-TST-03 | `BLOCKED_EXTERNAL_DEPENDENCY` | Reliability | `ci/check_quality_report.py`, `ci/check_mutations.py`, `ci/tests/test_mutation_gates.py`, `frontend/e2e/synthetic.spec.ts` |
| SH-TST-04 | `LOCALLY_AND_CI_VERIFIED` | Testing | `ci/check_quality_report.py`, `ci/check_mutations.py`, `ci/tests/test_mutation_gates.py`, `frontend/e2e/synthetic.spec.ts` |
| SH-ARC-01 | `LOCALLY_AND_CI_VERIFIED` | Architecture | `docs/adr/0001-native-only-no-containers.md`, `pyproject.toml`, `ci/tests/test_traceability.py` |
| SH-ARC-02 | `LOCALLY_AND_CI_VERIFIED` | Architecture | `docs/adr/0001-native-only-no-containers.md`, `pyproject.toml`, `ci/tests/test_traceability.py` |
| SH-ARC-03 | `LOCALLY_AND_CI_VERIFIED` | Traceability | `docs/adr/0001-native-only-no-containers.md`, `pyproject.toml`, `ci/tests/test_traceability.py` |
| SH-ARC-04 | `LOCALLY_AND_CI_VERIFIED` | Traceability | `docs/adr/0001-native-only-no-containers.md`, `pyproject.toml`, `ci/tests/test_traceability.py` |
| SH-API-01 | `LOCALLY_AND_CI_VERIFIED` | API contracts | `docs/openapi.snapshot.json`, `ci/check_openapi.py`, `backend/tests/test_security_and_contracts.py`, `ci/tests/test_wave2_gates.py` |
| SH-API-02 | `LOCALLY_AND_CI_VERIFIED` | API contracts | `docs/openapi.snapshot.json`, `ci/check_openapi.py`, `backend/tests/test_security_and_contracts.py`, `ci/tests/test_wave2_gates.py` |
| SH-API-03 | `LOCALLY_AND_CI_VERIFIED` | API resource limits | `docs/openapi.snapshot.json`, `ci/check_openapi.py`, `backend/tests/test_security_and_contracts.py`, `ci/tests/test_wave2_gates.py` |
| AI-ARC-01 | `LOCALLY_AND_CI_VERIFIED` | Agent architecture | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-ARC-02 | `LOCALLY_AND_CI_VERIFIED` | Agent architecture | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-HAR-01 | `LOCALLY_AND_CI_VERIFIED` | Harness engineering | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-HAR-02 | `LOCALLY_AND_CI_VERIFIED` | Harness engineering | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-HAR-03 | `LOCALLY_AND_CI_VERIFIED` | Harness engineering | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-HAR-04 | `LOCALLY_AND_CI_VERIFIED` | Harness engineering | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-HAR-05 | `LOCALLY_AND_CI_VERIFIED` | Harness engineering | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-CTX-01 | `LOCALLY_AND_CI_VERIFIED` | Context engineering | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-CTX-02 | `LOCALLY_AND_CI_VERIFIED` | Context engineering | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-CTX-03 | `LOCALLY_AND_CI_VERIFIED` | Context engineering | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-GRD-01 | `LOCALLY_AND_CI_VERIFIED` | Guardrails | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-GRD-02 | `LOCALLY_AND_CI_VERIFIED` | Provider privacy | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-GRD-03 | `LOCALLY_AND_CI_VERIFIED` | Model provenance | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-EVAL-01 | `LOCALLY_AND_CI_VERIFIED` | AI evaluation | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-EVAL-02 | `LOCALLY_AND_CI_VERIFIED` | AI evaluation | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-EVAL-03 | `LOCALLY_AND_CI_VERIFIED` | AI evaluation | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-EVAL-04 | `LOCALLY_AND_CI_VERIFIED` | AI evaluation | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-EVAL-05 | `LOCALLY_AND_CI_VERIFIED` | AI evaluation | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-EVAL-06 | `LOCALLY_AND_CI_VERIFIED` | AI evaluation | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-EVAL-07 | `LOCALLY_AND_CI_VERIFIED` | AI evaluation | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-EVAL-08 | `LOCALLY_AND_CI_VERIFIED` | AI evaluation | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-EVAL-09 | `LOCALLY_AND_CI_VERIFIED` | AI evaluation | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-EVAL-10 | `LOCALLY_AND_CI_VERIFIED` | AI evaluation | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-EVAL-11 | `LOCALLY_AND_CI_VERIFIED` | AI evaluation | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-OPS-01 | `LOCALLY_AND_CI_VERIFIED` | LLMOps | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| AI-OPS-02 | `LOCALLY_AND_CI_VERIFIED` | LLMOps | `backend/clashbolt/model_planner.py`, `backend/clashbolt/prompts/local_inventory_plan_v1.json`, `backend/tests/test_ai_governance.py`, `backend/tests/test_ai_harness.py` |
| CB-X-01 | `LOCALLY_AND_CI_VERIFIED` | Traceability | `docs/INTERLEAVE_ATOMIC_REGISTER.json`, `ci/check_traceability.py`, `ci/tests/test_traceability.py` |
| CB-X-02 | `LOCALLY_AND_CI_VERIFIED` | AI evaluation / scope | `backend/clashbolt/experiment.py`, `docs/reports/planner_comparison_dev.json`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-X-03 | `LOCALLY_AND_CI_VERIFIED` | AI evaluation | `backend/clashbolt/benchmarks.py`, `docs/reports/planner_comparison_dev.json`, `backend/tests/test_benchmarks_and_eval.py` |
| CB-X-04 | `LOCALLY_AND_CI_VERIFIED` | Scope enforcement | `backend/clashbolt/experiment.py`, `backend/clashbolt/fixture_runner.py`, `backend/tests/test_security_and_contracts.py` |
