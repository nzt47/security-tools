# 模块依赖图（自动生成）

```mermaid
flowchart LR
    classDef violation fill:#ff4444,stroke:#cc0000,color:#fff,stroke-width:2px
    classDef crosslayer fill:#fff3cd,stroke:#ffc107,color:#664d03
    subgraph alarms [alarms]
        agent_alarms["agent.alarms"]:::crosslayer
        agent_alarms_api["agent.alarms.api"]
        agent_alarms_collector["agent.alarms.collector"]:::crosslayer
        agent_alarms_notify["agent.alarms.notify"]
        agent_alarms_prometheus_source["agent.alarms.prometheus_source"]
        agent_alarms_promql["agent.alarms.promql"]
        agent_alarms_rules["agent.alarms.rules"]:::crosslayer
        agent_alarms_samples["agent.alarms.samples"]
        agent_alarms_sources["agent.alarms.sources"]
        agent_alarms_store["agent.alarms.store"]:::crosslayer
    end
    subgraph audit [audit]
        agent_audit["agent.audit"]:::crosslayer
        agent_audit_chain["agent.audit.chain"]:::crosslayer
        agent_audit_facade["agent.audit.facade"]:::crosslayer
        agent_audit_logger["agent.audit.logger"]
        agent_audit_migration["agent.audit.migration"]
        agent_audit_observability["agent.audit.observability"]
        agent_audit_seq_journal["agent.audit.seq_journal"]
        agent_audit_ui_middleware["agent.audit.ui_middleware"]:::crosslayer
    end
    subgraph caching [caching]
        agent_caching_multi_level_cache["agent.caching.multi_level_cache"]:::crosslayer
        agent_caching_observability["agent.caching.observability"]
    end
    subgraph capregistry [capregistry]
        agent_capregistry["agent.capregistry"]:::crosslayer
        agent_capregistry_identity["agent.capregistry.identity"]:::crosslayer
        agent_capregistry_invoke["agent.capregistry.invoke"]:::crosslayer
        agent_capregistry_loader["agent.capregistry.loader"]
        agent_capregistry_pruning["agent.capregistry.pruning"]:::crosslayer
        agent_capregistry_skillsearch["agent.capregistry.skillsearch"]:::crosslayer
        agent_capregistry_toolset_hash["agent.capregistry.toolset_hash"]
        agent_capregistry_view["agent.capregistry.view"]
    end
    subgraph cognitive [cognitive]
        agent_cognitive["agent.cognitive"]
        agent_cognitive_actor_critic["agent.cognitive.actor_critic"]
        agent_cognitive_critic["agent.cognitive.critic"]
        agent_cognitive_debate["agent.cognitive.debate"]
        agent_cognitive_failure_analysis["agent.cognitive.failure_analysis"]:::crosslayer
        agent_cognitive_failure_bucket["agent.cognitive.failure_bucket"]
        agent_cognitive_failure_collector["agent.cognitive.failure_collector"]
        agent_cognitive_knowledge["agent.cognitive.knowledge"]
        agent_cognitive_logging_integration["agent.cognitive.logging_integration"]
        agent_cognitive_loop["agent.cognitive.loop"]
        agent_cognitive_observability["agent.cognitive.observability"]
        agent_cognitive_prompt_optimizer["agent.cognitive.prompt_optimizer"]:::crosslayer
        agent_cognitive_reflection["agent.cognitive.reflection"]:::crosslayer
    end
    subgraph collab [collab]
        agent_collab["agent.collab"]:::crosslayer
        agent_collab_context_block["agent.collab.context_block"]:::crosslayer
        agent_collab_git_activity["agent.collab.git_activity"]
    end
    subgraph common [common]
        agent_common_stop_mixin["agent.common.stop_mixin"]:::crosslayer
    end
    subgraph config [config]
        agent_config["agent.config"]:::crosslayer
        agent_config_etcd_config_client["agent.config.etcd_config_client"]
    end
    subgraph context [context]
        agent_context["agent.context"]:::crosslayer
        agent_context_ask["agent.context.ask"]:::crosslayer
        agent_context_assembler["agent.context.assembler"]:::crosslayer
        agent_context_checkpoint["agent.context.checkpoint"]:::crosslayer
        agent_context_cot_translate["agent.context.cot_translate"]
        agent_context_goal["agent.context.goal"]:::crosslayer
        agent_context_image_offload["agent.context.image_offload"]:::crosslayer
        agent_context_in_turn_budget["agent.context.in_turn_budget"]
        agent_context_plan_mode["agent.context.plan_mode"]:::crosslayer
        agent_context_rollover["agent.context.rollover"]
        agent_context_session_bind["agent.context.session_bind"]
        agent_context_session_insight["agent.context.session_insight"]
        agent_context_session_title["agent.context.session_title"]:::crosslayer
        agent_context_spill["agent.context.spill"]:::crosslayer
        agent_context_tool_result_pruner["agent.context.tool_result_pruner"]:::crosslayer
        agent_context_window_policy["agent.context.window_policy"]:::crosslayer
        agent_context_work_mode["agent.context.work_mode"]:::crosslayer
    end
    subgraph core [core]
        agent_ab_testing["agent.ab_testing"]
        agent_agent_prompt_tasks["agent.agent_prompt_tasks"]:::crosslayer
        agent_api_envelope["agent.api_envelope"]:::crosslayer
        agent_api_gateway["agent.api_gateway"]
        agent_api_gateway_flask["agent.api_gateway_flask"]
        agent_approval_surface["agent.approval_surface"]:::crosslayer
        agent_async_executor["agent.async_executor"]:::crosslayer
        agent_auto_tuner["agent.auto_tuner"]
        agent_autonomy["agent.autonomy"]:::crosslayer
        agent_behavior_controller["agent.behavior_controller"]:::crosslayer
        agent_browser_remote["agent.browser_remote"]
        agent_build_info["agent.build_info"]
        agent_chat_limits["agent.chat_limits"]:::crosslayer
        agent_circuit_breaker["agent.circuit_breaker"]:::crosslayer
        agent_code_review["agent.code_review"]:::crosslayer
        agent_compression_tools["agent.compression_tools"]:::crosslayer
        agent_data_analytics["agent.data_analytics"]
        agent_data_process_tools["agent.data_process_tools"]:::crosslayer
        agent_diagram_tools["agent.diagram_tools"]:::crosslayer
        agent_diff_tools["agent.diff_tools"]:::crosslayer
        agent_digital_life["agent.digital_life"]:::crosslayer
        agent_digital_life_persona["agent.digital_life_persona"]
        agent_digital_life_state["agent.digital_life_state"]
        agent_disaster_recovery["agent.disaster_recovery"]:::crosslayer
        agent_dsml_adapter["agent.dsml_adapter"]
        agent_env_config_manager["agent.env_config_manager"]:::crosslayer
        agent_error_handler["agent.error_handler"]:::crosslayer
        agent_error_reporting_config["agent.error_reporting_config"]:::crosslayer
        agent_feedback["agent.feedback"]:::crosslayer
        agent_git_worktree["agent.git_worktree"]
        agent_graceful_degrade["agent.graceful_degrade"]:::crosslayer
        agent_jsonl_history["agent.jsonl_history"]:::crosslayer
        agent_lazy_loader_async["agent.lazy_loader_async"]
        agent_learning_budget["agent.learning_budget"]
        agent_learning_metrics["agent.learning_metrics"]:::crosslayer
        agent_learning_metrics_api["agent.learning_metrics_api"]
        agent_llm_default["agent.llm_default"]:::crosslayer
        agent_llm_idle_gate["agent.llm_idle_gate"]
        agent_llm_key["agent.llm_key"]:::crosslayer
        agent_llm_monitor["agent.llm_monitor"]:::crosslayer
        agent_llm_response_cache["agent.llm_response_cache"]:::crosslayer
        agent_logging_utils["agent.logging_utils"]:::crosslayer
        agent_mcp_executor["agent.mcp_executor"]
        agent_memory_optimized["agent.memory_optimized"]
        agent_modules_api["agent.modules_api"]
        agent_modules_registry["agent.modules_registry"]
        agent_multi_tenant["agent.multi_tenant"]
        agent_network_config["agent.network_config"]:::crosslayer
        agent_p6_config_loader["agent.p6_config_loader"]
        agent_p6_snapshot["agent.p6_snapshot"]
        agent_pdf_tools["agent.pdf_tools"]:::crosslayer
        agent_performance_logging["agent.performance_logging"]
        agent_performance_monitor["agent.performance_monitor"]
        agent_permission_system["agent.permission_system"]:::crosslayer
        agent_proc_tree["agent.proc_tree"]:::crosslayer
        agent_prometheus_exporter["agent.prometheus_exporter"]:::crosslayer
        agent_prompt_conflict["agent.prompt_conflict"]
        agent_prompt_tiers["agent.prompt_tiers"]:::crosslayer
        agent_pty_session["agent.pty_session"]
        agent_rate_limiter["agent.rate_limiter"]:::crosslayer
        agent_response_workflows["agent.response_workflows"]:::crosslayer
        agent_runtime_capability["agent.runtime_capability"]
        agent_safe_paths["agent.safe_paths"]:::crosslayer
        agent_safety_guard["agent.safety_guard"]
        agent_schedule_rrule["agent.schedule_rrule"]
        agent_scheduling["agent.scheduling"]:::crosslayer
        agent_search_aggregator["agent.search_aggregator"]:::crosslayer
        agent_search_performance_monitor["agent.search_performance_monitor"]
        agent_security_utils["agent.security_utils"]
        agent_sensor_config["agent.sensor_config"]:::crosslayer
        agent_server_auth["agent.server_auth"]:::crosslayer
        agent_server_port_guard["agent.server_port_guard"]
        agent_session_import["agent.session_import"]
        agent_session_inbox["agent.session_inbox"]:::crosslayer
        agent_session_manager["agent.session_manager"]:::crosslayer
        agent_session_turns["agent.session_turns"]
        agent_session_usage["agent.session_usage"]
        agent_state_manager["agent.state_manager"]:::crosslayer
        agent_system_prompt_config["agent.system_prompt_config"]:::crosslayer
        agent_system_prompt_manager["agent.system_prompt_manager"]:::crosslayer
        agent_system_tools["agent.system_tools"]:::crosslayer
        agent_task_scheduler["agent.task_scheduler"]:::crosslayer
        agent_test_permission_system["agent.test_permission_system"]
        agent_text_tools["agent.text_tools"]:::crosslayer
        agent_timeout_budget["agent.timeout_budget"]:::crosslayer
        agent_tool_approval["agent.tool_approval"]
        agent_tool_calling["agent.tool_calling"]:::crosslayer
        agent_tool_exemptions["agent.tool_exemptions"]
        agent_tool_fewshot_store["agent.tool_fewshot_store"]:::crosslayer
        agent_tool_gate["agent.tool_gate"]:::crosslayer
        agent_tool_hooks["agent.tool_hooks"]:::crosslayer
        agent_tool_router["agent.tool_router"]:::crosslayer
        agent_tool_router_hybrid["agent.tool_router_hybrid"]:::crosslayer
        agent_tool_router_reranker["agent.tool_router_reranker"]:::crosslayer
        agent_tool_schema_pruner["agent.tool_schema_pruner"]:::crosslayer
        agent_tools_prompt_guard["agent.tools_prompt_guard"]:::crosslayer
        agent_topics["agent.topics"]:::crosslayer
        agent_v2_performance_patch["agent.v2_performance_patch"]
        agent_weekly_report_generator["agent.weekly_report_generator"]:::crosslayer
    end
    subgraph dao [dao]
        agent_data_observability["agent.data.observability"]
    end
    subgraph descriptors [descriptors]
        agent_descriptors_backfill["agent.descriptors.backfill"]:::crosslayer
        agent_descriptors_bridge["agent.descriptors.bridge"]:::crosslayer
        agent_descriptors_registry["agent.descriptors.registry"]:::crosslayer
        agent_descriptors_stage_contract["agent.descriptors.stage_contract"]:::crosslayer
    end
    subgraph digestion [digestion]
        agent_digestion["agent.digestion"]:::crosslayer
        agent_digestion_capability["agent.digestion.capability"]
        agent_digestion_case_cost["agent.digestion.case_cost"]
        agent_digestion_cases["agent.digestion.cases"]:::crosslayer
        agent_digestion_cleaning["agent.digestion.cleaning"]
        agent_digestion_gate["agent.digestion.gate"]
        agent_digestion_generation["agent.digestion.generation"]
        agent_digestion_internalize["agent.digestion.internalize"]:::crosslayer
        agent_digestion_isolation["agent.digestion.isolation"]:::crosslayer
        agent_digestion_judge_runtime["agent.digestion.judge_runtime"]
        agent_digestion_probe["agent.digestion.probe"]
        agent_digestion_real_capture["agent.digestion.real_capture"]
        agent_digestion_resolutions["agent.digestion.resolutions"]
        agent_digestion_sandbox["agent.digestion.sandbox"]:::crosslayer
        agent_digestion_service["agent.digestion.service"]
        agent_digestion_shadow["agent.digestion.shadow"]:::crosslayer
        agent_digestion_stage["agent.digestion.stage"]:::crosslayer
        agent_digestion_takeover["agent.digestion.takeover"]
    end
    subgraph eval [eval]
        agent_eval["agent.eval"]:::crosslayer
        agent_eval_anchor["agent.eval.anchor"]
        agent_eval_baseline["agent.eval.baseline"]:::crosslayer
        agent_eval_calibration["agent.eval.calibration"]
        agent_eval_cases["agent.eval.cases"]
        agent_eval_checkers["agent.eval.checkers"]
        agent_eval_metrics["agent.eval.metrics"]:::crosslayer
        agent_eval_prompt_ablation["agent.eval.prompt_ablation"]
        agent_eval_runner["agent.eval.runner"]
        agent_eval_solvers["agent.eval.solvers"]
    end
    subgraph evolution [evolution]
        agent_evolution_injector["agent.evolution.injector"]:::crosslayer
    end
    subgraph experience_cli [experience_cli]
        agent_experience_cli["agent.experience_cli"]
        agent_experience_cli__common["agent.experience_cli._common"]:::crosslayer
        agent_experience_cli_evaluate["agent.experience_cli.evaluate"]
        agent_experience_cli_extract["agent.experience_cli.extract"]:::crosslayer
        agent_experience_cli_ingest["agent.experience_cli.ingest"]
        agent_experience_cli_inspect["agent.experience_cli.inspect"]
        agent_experience_cli_trae_md["agent.experience_cli.trae_md"]
    end
    subgraph extensions [extensions]
        agent_extensions["agent.extensions"]
        agent_extensions_base["agent.extensions.base"]:::crosslayer
        agent_extensions_channel_bridge["agent.extensions.channel_bridge"]:::crosslayer
        agent_extensions_channel_env_bridge["agent.extensions.channel_env_bridge"]:::crosslayer
        agent_extensions_channel_health["agent.extensions.channel_health"]:::crosslayer
        agent_extensions_channels_installer["agent.extensions.channels_installer"]:::crosslayer
        agent_extensions_dependency_manager["agent.extensions.dependency_manager"]
        agent_extensions_installer["agent.extensions.installer"]
        agent_extensions_manager["agent.extensions.manager"]:::crosslayer
        agent_extensions_market["agent.extensions.market"]:::crosslayer
        agent_extensions_mcp_installer["agent.extensions.mcp_installer"]
        agent_extensions_observability["agent.extensions.observability"]
        agent_extensions_plugin_process["agent.extensions.plugin_process"]
        agent_extensions_plugins_installer["agent.extensions.plugins_installer"]
        agent_extensions_sandbox["agent.extensions.sandbox"]
        agent_extensions_security_check_skill["agent.extensions.security_check_skill"]
        agent_extensions_security_checker["agent.extensions.security_checker"]:::crosslayer
        agent_extensions_skills_installer["agent.extensions.skills_installer"]
        agent_extensions_store["agent.extensions.store"]:::crosslayer
    end
    subgraph feedback_collector [feedback_collector]
        agent_feedback_collector["agent.feedback_collector"]:::crosslayer
    end
    subgraph guardrails [guardrails]
        agent_guardrails["agent.guardrails"]:::crosslayer
        agent_guardrails_boundary_words["agent.guardrails.boundary_words"]:::crosslayer
        agent_guardrails_capability_exposure["agent.guardrails.capability_exposure"]
        agent_guardrails_egress_chain["agent.guardrails.egress_chain"]
        agent_guardrails_egress_guard["agent.guardrails.egress_guard"]:::crosslayer
        agent_guardrails_foreign_taint["agent.guardrails.foreign_taint"]:::crosslayer
        agent_guardrails_injection_defense["agent.guardrails.injection_defense"]:::crosslayer
        agent_guardrails_input_guard["agent.guardrails.input_guard"]:::crosslayer
        agent_guardrails_instruction_data["agent.guardrails.instruction_data"]:::crosslayer
        agent_guardrails_observability["agent.guardrails.observability"]
        agent_guardrails_output_guard["agent.guardrails.output_guard"]:::crosslayer
        agent_guardrails_output_schema["agent.guardrails.output_schema"]
        agent_guardrails_safe_render["agent.guardrails.safe_render"]:::crosslayer
        agent_guardrails_ssrf_guard["agent.guardrails.ssrf_guard"]:::crosslayer
        agent_guardrails_untrusted_ingest["agent.guardrails.untrusted_ingest"]:::crosslayer
    end
    subgraph handoff [handoff]
        agent_handoff_handoff_generator["agent.handoff.handoff_generator"]
    end
    subgraph health [health]
        agent_health_assessor["agent.health.assessor"]:::crosslayer
        agent_health_collector["agent.health.collector"]
        agent_health_dashboard["agent.health.dashboard"]:::crosslayer
        agent_health_health_score["agent.health.health_score"]:::crosslayer
        agent_health_observability["agent.health.observability"]
        agent_health_probes["agent.health.probes"]
        agent_health_storage["agent.health.storage"]:::crosslayer
    end
    subgraph human_in_the_loop [human_in_the_loop]
        agent_human_in_the_loop["agent.human_in_the_loop"]
        agent_human_in_the_loop_ethics["agent.human_in_the_loop.ethics"]:::crosslayer
        agent_human_in_the_loop_hitl["agent.human_in_the_loop.hitl"]:::crosslayer
        agent_human_in_the_loop_observability["agent.human_in_the_loop.observability"]
        agent_human_in_the_loop_takeover_queue["agent.human_in_the_loop.takeover_queue"]:::crosslayer
    end
    subgraph inbound [inbound]
        agent_inbound_readonly["agent.inbound.readonly"]:::crosslayer
        agent_inbound_readonly_guard["agent.inbound.readonly_guard"]:::crosslayer
        agent_inbound_telegram["agent.inbound.telegram"]
    end
    subgraph ingestion [ingestion]
        agent_ingestion["agent.ingestion"]:::crosslayer
        agent_ingestion_adapters_base["agent.ingestion.adapters.base"]
        agent_ingestion_autobind["agent.ingestion.autobind"]
        agent_ingestion_converter["agent.ingestion.converter"]
        agent_ingestion_drafts["agent.ingestion.drafts"]
        agent_ingestion_governance["agent.ingestion.governance"]
        agent_ingestion_register_draft["agent.ingestion.register_draft"]
        agent_ingestion_remote["agent.ingestion.remote"]
        agent_ingestion_rewrite["agent.ingestion.rewrite"]:::crosslayer
        agent_ingestion_service["agent.ingestion.service"]
        agent_ingestion_store_search["agent.ingestion.store_search"]
        agent_ingestion_toolbuild["agent.ingestion.toolbuild"]
    end
    subgraph knowledge [knowledge]
        agent_knowledge["agent.knowledge"]:::crosslayer
        agent_knowledge___main__["agent.knowledge.__main__"]
        agent_knowledge_audit_entry["agent.knowledge.audit_entry"]
        agent_knowledge_audit_job["agent.knowledge.audit_job"]
        agent_knowledge_batch_import["agent.knowledge.batch_import"]:::crosslayer
        agent_knowledge_card["agent.knowledge.card"]:::crosslayer
        agent_knowledge_conflict["agent.knowledge.conflict"]
        agent_knowledge_convert["agent.knowledge.convert"]
        agent_knowledge_discuss["agent.knowledge.discuss"]
        agent_knowledge_distill["agent.knowledge.distill"]
        agent_knowledge_distill_feedback["agent.knowledge.distill_feedback"]
        agent_knowledge_index["agent.knowledge.index"]
        agent_knowledge_ingest["agent.knowledge.ingest"]
        agent_knowledge_lifecycle["agent.knowledge.lifecycle"]
        agent_knowledge_light_loader["agent.knowledge.light_loader"]
        agent_knowledge_link_cache["agent.knowledge.link_cache"]
        agent_knowledge_links["agent.knowledge.links"]
        agent_knowledge_links_index["agent.knowledge.links_index"]:::crosslayer
        agent_knowledge_lint["agent.knowledge.lint"]:::crosslayer
        agent_knowledge_logbook["agent.knowledge.logbook"]
        agent_knowledge_observability["agent.knowledge.observability"]
        agent_knowledge_prompts["agent.knowledge.prompts"]
        agent_knowledge_reporting["agent.knowledge.reporting"]
        agent_knowledge_schema["agent.knowledge.schema"]:::crosslayer
        agent_knowledge_search["agent.knowledge.search"]:::crosslayer
        agent_knowledge_skill_bridge["agent.knowledge.skill_bridge"]
        agent_knowledge_tools["agent.knowledge.tools"]:::crosslayer
        agent_knowledge_watcher["agent.knowledge.watcher"]
        agent_knowledge_workflow["agent.knowledge.workflow"]
    end
    subgraph lazy_loader [lazy_loader]
        agent_lazy_loader["agent.lazy_loader"]:::crosslayer
        agent_lazy_loader__core["agent.lazy_loader._core"]:::crosslayer
        agent_lazy_loader_observability["agent.lazy_loader.observability"]
    end
    subgraph learning [learning]
        agent_learning_behavior_drift["agent.learning.behavior_drift"]:::crosslayer
        agent_learning_novelty_hooks["agent.learning.novelty_hooks"]:::crosslayer
        agent_learning_perception_cycle["agent.learning.perception_cycle"]:::crosslayer
    end
    subgraph lines [lines]
        agent_lines["agent.lines"]:::crosslayer
        agent_lines_assembler["agent.lines.assembler"]
        agent_lines_callability["agent.lines.callability"]:::crosslayer
        agent_lines_context_window["agent.lines.context_window"]:::crosslayer
        agent_lines_integration["agent.lines.integration"]:::crosslayer
        agent_lines_location["agent.lines.location"]
        agent_lines_models["agent.lines.models"]:::crosslayer
        agent_lines_registry["agent.lines.registry"]:::crosslayer
        agent_lines_skillpack["agent.lines.skillpack"]
    end
    subgraph log_system [log_system]
        agent_log_system_dashboard["agent.log_system.dashboard"]
        agent_log_system_emoji_map["agent.log_system.emoji_map"]
        agent_log_system_formatter["agent.log_system.formatter"]
        agent_log_system_handlers["agent.log_system.handlers"]
        agent_log_system_introspection["agent.log_system.introspection"]
        agent_log_system_models["agent.log_system.models"]
        agent_log_system_observability["agent.log_system.observability"]
        agent_log_system_optimized_storage["agent.log_system.optimized_storage"]
        agent_log_system_safe_logger["agent.log_system.safe_logger"]
        agent_log_system_storage["agent.log_system.storage"]:::crosslayer
    end
    subgraph maintenance [maintenance]
        agent_maintenance["agent.maintenance"]:::crosslayer
        agent_maintenance_observation_watch["agent.maintenance.observation_watch"]
        agent_maintenance_zero_token_jobs["agent.maintenance.zero_token_jobs"]:::crosslayer
    end
    subgraph memory [memory]
        agent_memory["agent.memory"]
        agent_memory_adapters["agent.memory.adapters"]
        agent_memory_adapters_holographic_adapter["agent.memory.adapters.holographic_adapter"]
        agent_memory_adapters_mem0_adapter["agent.memory.adapters.mem0_adapter"]
        agent_memory_base["agent.memory.base"]
        agent_memory_broker["agent.memory.broker"]:::crosslayer
        agent_memory_consolidation["agent.memory.consolidation"]:::crosslayer
        agent_memory_context_assembler["agent.memory.context_assembler"]
        agent_memory_file_watcher["agent.memory.file_watcher"]
        agent_memory_filter["agent.memory.filter"]
        agent_memory_forgetting["agent.memory.forgetting"]
        agent_memory_hotness_scorer["agent.memory.hotness_scorer"]
        agent_memory_identity["agent.memory.identity"]
        agent_memory_layered_store["agent.memory.layered_store"]:::crosslayer
        agent_memory_long_term_memory["agent.memory.long_term_memory"]:::crosslayer
        agent_memory_ltm_archive["agent.memory.ltm_archive"]
        agent_memory_markdown_syncer["agent.memory.markdown_syncer"]
        agent_memory_observability["agent.memory.observability"]
        agent_memory_quota["agent.memory.quota"]:::crosslayer
        agent_memory_reviewer["agent.memory.reviewer"]:::crosslayer
        agent_memory_router["agent.memory.router"]:::crosslayer
        agent_memory_scoped_store["agent.memory.scoped_store"]:::crosslayer
        agent_memory_short_term_memory["agent.memory.short_term_memory"]:::crosslayer
        agent_memory_taxonomy["agent.memory.taxonomy"]:::crosslayer
        agent_memory_tenancy["agent.memory.tenancy"]
        agent_memory_topic_policy["agent.memory.topic_policy"]:::crosslayer
    end
    subgraph memory_import [memory_import]
        agent_memory_import["agent.memory_import"]:::crosslayer
        agent_memory_import_migrate["agent.memory_import.migrate"]
        agent_memory_import_models["agent.memory_import.models"]:::crosslayer
        agent_memory_import_readers["agent.memory_import.readers"]:::crosslayer
        agent_memory_import_redact["agent.memory_import.redact"]
        agent_memory_import_service["agent.memory_import.service"]
        agent_memory_import_summarize["agent.memory_import.summarize"]
        agent_memory_import_targets["agent.memory_import.targets"]
        agent_memory_import_transcript["agent.memory_import.transcript"]
    end
    subgraph model_router [model_router]
        agent_model_router_adapters["agent.model_router.adapters"]:::crosslayer
        agent_model_router_cost_tracker["agent.model_router.cost_tracker"]:::crosslayer
        agent_model_router_observability["agent.model_router.observability"]
        agent_model_router_router["agent.model_router.router"]
    end
    subgraph monitoring [monitoring]
        agent_monitoring["agent.monitoring"]:::crosslayer
        agent_monitoring_alarm_metrics["agent.monitoring.alarm_metrics"]
        agent_monitoring_alert_evaluator["agent.monitoring.alert_evaluator"]:::crosslayer
        agent_monitoring_alert_manager["agent.monitoring.alert_manager"]:::crosslayer
        agent_monitoring_alert_notifier["agent.monitoring.alert_notifier"]
        agent_monitoring_business_metrics["agent.monitoring.business_metrics"]:::crosslayer
        agent_monitoring_chaos_injector["agent.monitoring.chaos_injector"]
        agent_monitoring_ci_status["agent.monitoring.ci_status"]:::crosslayer
        agent_monitoring_config_observability["agent.monitoring.config_observability"]
        agent_monitoring_cost_brake["agent.monitoring.cost_brake"]:::crosslayer
        agent_monitoring_coverage_gaps["agent.monitoring.coverage_gaps"]:::crosslayer
        agent_monitoring_declared_units["agent.monitoring.declared_units"]
        agent_monitoring_decorators["agent.monitoring.decorators"]
        agent_monitoring_dependency_probe["agent.monitoring.dependency_probe"]:::crosslayer
        agent_monitoring_error_reporter["agent.monitoring.error_reporter"]
        agent_monitoring_insights["agent.monitoring.insights"]:::crosslayer
        agent_monitoring_llm_monitor["agent.monitoring.llm_monitor"]:::crosslayer
        agent_monitoring_log_anomaly["agent.monitoring.log_anomaly"]
        agent_monitoring_loki["agent.monitoring.loki"]:::crosslayer
        agent_monitoring_metrics["agent.monitoring.metrics"]:::crosslayer
        agent_monitoring_observability_config["agent.monitoring.observability_config"]:::crosslayer
        agent_monitoring_observability_optimizations["agent.monitoring.observability_optimizations"]
        agent_monitoring_optimized_metrics["agent.monitoring.optimized_metrics"]
        agent_monitoring_performance["agent.monitoring.performance"]:::crosslayer
        agent_monitoring_performance_optimization["agent.monitoring.performance_optimization"]
        agent_monitoring_prometheus["agent.monitoring.prometheus"]:::crosslayer
        agent_monitoring_replay_storage["agent.monitoring.replay_storage"]:::crosslayer
        agent_monitoring_resource_monitor["agent.monitoring.resource_monitor"]
        agent_monitoring_search["agent.monitoring.search"]:::crosslayer
        agent_monitoring_self_healer["agent.monitoring.self_healer"]
        agent_monitoring_sensitive_data_filter["agent.monitoring.sensitive_data_filter"]:::crosslayer
        agent_monitoring_slo_report_scheduler["agent.monitoring.slo_report_scheduler"]
        agent_monitoring_trace_http_client["agent.monitoring.trace_http_client"]
        agent_monitoring_tracing["agent.monitoring.tracing"]:::crosslayer
        agent_monitoring_tracing_cache["agent.monitoring.tracing_cache"]
        agent_monitoring_tracing_config["agent.monitoring.tracing_config"]
        agent_monitoring_tracing_perf["agent.monitoring.tracing_perf"]
        agent_monitoring_tracing_sampling["agent.monitoring.tracing_sampling"]
        agent_monitoring_unit_monitor["agent.monitoring.unit_monitor"]
        agent_monitoring_unit_probes["agent.monitoring.unit_probes"]
        agent_monitoring_utils["agent.monitoring.utils"]
    end
    subgraph network [network]
        agent_network["agent.network"]
        agent_network_config_validator["agent.network.config_validator"]
        agent_network_observability["agent.network.observability"]
    end
    subgraph observability [observability]
        agent_observability["agent.observability"]:::crosslayer
        agent_observability_acr["agent.observability.acr"]:::crosslayer
        agent_observability_arch_rules["agent.observability.arch_rules"]
        agent_observability_cost_calibration["agent.observability.cost_calibration"]
        agent_observability_dependency_graph["agent.observability.dependency_graph"]
        agent_observability_escape["agent.observability.escape"]:::crosslayer
        agent_observability_events["agent.observability.events"]:::crosslayer
        agent_observability_model_degrade["agent.observability.model_degrade"]:::crosslayer
        agent_observability_subscriber["agent.observability.subscriber"]:::crosslayer
        agent_observability_tool_trace["agent.observability.tool_trace"]:::crosslayer
        agent_observability_trace_v2["agent.observability.trace_v2"]:::crosslayer
        agent_observability_tracer["agent.observability.tracer"]:::crosslayer
        agent_observability_utc["agent.observability.utc"]:::crosslayer
    end
    subgraph office [office]
        agent_office_docx_text["agent.office.docx_text"]:::crosslayer
        agent_office_pptx_text["agent.office.pptx_text"]:::crosslayer
        agent_office_writers["agent.office.writers"]:::crosslayer
        agent_office_xlsx_text["agent.office.xlsx_text"]:::crosslayer
    end
    subgraph orchestration [orchestration]
        agent_orchestration["agent.orchestration"]:::crosslayer
        agent_orchestration_paths["agent.orchestration.paths"]
        agent_orchestration_runs["agent.orchestration.runs"]
        agent_orchestration_runtime["agent.orchestration.runtime"]
        agent_orchestration_state["agent.orchestration.state"]
        agent_orchestration_whitelist["agent.orchestration.whitelist"]
    end
    subgraph orchestrator [orchestrator]
        agent_orchestrator["agent.orchestrator"]:::crosslayer
        agent_orchestrator_dialog_state["agent.orchestrator.dialog_state"]
        agent_orchestrator_lifecycle_manager["agent.orchestrator.lifecycle_manager"]
        agent_orchestrator_message_handler["agent.orchestrator.message_handler"]
        agent_orchestrator_observability["agent.orchestrator.observability"]
        agent_orchestrator_orchestrator["agent.orchestrator.orchestrator"]:::crosslayer
        agent_orchestrator_prompt_builder["agent.orchestrator.prompt_builder"]:::crosslayer
        agent_orchestrator_response_builder["agent.orchestrator.response_builder"]
        agent_orchestrator_routing_observability["agent.orchestrator.routing_observability"]:::crosslayer
        agent_orchestrator_status_reporter["agent.orchestrator.status_reporter"]
        agent_orchestrator_subagent_manager["agent.orchestrator.subagent_manager"]
        agent_orchestrator_task_dispatcher["agent.orchestrator.task_dispatcher"]
        agent_orchestrator_turn_state["agent.orchestrator.turn_state"]
    end
    subgraph p6 [p6]
        agent_p6["agent.p6"]
        agent_p6_frequency["agent.p6.frequency"]
        agent_p6_observability["agent.p6.observability"]
        agent_p6_performance["agent.p6.performance"]
        agent_p6_snapshot["agent.p6.snapshot"]
    end
    subgraph policy [policy]
        agent_policy["agent.policy"]:::crosslayer
        agent_policy_decisions["agent.policy.decisions"]
        agent_policy_egress["agent.policy.egress"]:::crosslayer
        agent_policy_engine["agent.policy.engine"]
        agent_policy_inbox["agent.policy.inbox"]
        agent_policy_matcher["agent.policy.matcher"]
        agent_policy_models["agent.policy.models"]
        agent_policy_signing["agent.policy.signing"]
        agent_policy_simulator["agent.policy.simulator"]
        agent_policy_store["agent.policy.store"]
        agent_policy_taint["agent.policy.taint"]:::crosslayer
    end
    subgraph preflight [preflight]
        agent_preflight["agent.preflight"]
        agent_preflight___main__["agent.preflight.__main__"]
        agent_preflight_runner["agent.preflight.runner"]
    end
    subgraph process_distill [process_distill]
        agent_process_distill["agent.process_distill"]
        agent_process_distill_distiller["agent.process_distill.distiller"]
        agent_process_distill_merge["agent.process_distill.merge"]
        agent_process_distill_models["agent.process_distill.models"]:::crosslayer
        agent_process_distill_prompts["agent.process_distill.prompts"]
        agent_process_distill_service["agent.process_distill.service"]:::crosslayer
        agent_process_distill_solidify["agent.process_distill.solidify"]:::crosslayer
        agent_process_distill_sources["agent.process_distill.sources"]
        agent_process_distill_tools["agent.process_distill.tools"]:::crosslayer
    end
    subgraph prompt_manager [prompt_manager]
        agent_prompt_manager_deployment["agent.prompt_manager.deployment"]
        agent_prompt_manager_observability["agent.prompt_manager.observability"]
        agent_prompt_manager_registry["agent.prompt_manager.registry"]
        agent_prompt_manager_roles["agent.prompt_manager.roles"]:::crosslayer
        agent_prompt_manager_storage["agent.prompt_manager.storage"]:::crosslayer
        agent_prompt_manager_version_control["agent.prompt_manager.version_control"]
    end
    subgraph quality [quality]
        agent_quality_observability["agent.quality.observability"]
    end
    subgraph repair [repair]
        agent_repair["agent.repair"]
        agent_repair_budget["agent.repair.budget"]
        agent_repair_delegate["agent.repair.delegate"]
        agent_repair_diagnose["agent.repair.diagnose"]
        agent_repair_gitio["agent.repair.gitio"]
        agent_repair_guardrails["agent.repair.guardrails"]
        agent_repair_locate["agent.repair.locate"]
        agent_repair_models["agent.repair.models"]
        agent_repair_patchapply["agent.repair.patchapply"]
        agent_repair_pipeline["agent.repair.pipeline"]
        agent_repair_policy["agent.repair.policy"]
        agent_repair_propose["agent.repair.propose"]
        agent_repair_trace["agent.repair.trace"]
        agent_repair_verify["agent.repair.verify"]
    end
    subgraph retention [retention]
        agent_retention["agent.retention"]
        agent_retention_archiver["agent.retention.archiver"]
        agent_retention_guard["agent.retention.guard"]
        agent_retention_manifest["agent.retention.manifest"]
        agent_retention_metrics["agent.retention.metrics"]
        agent_retention_policy["agent.retention.policy"]
        agent_retention_restorer["agent.retention.restorer"]
        agent_retention_scan["agent.retention.scan"]
        agent_retention_scheduler["agent.retention.scheduler"]
    end
    subgraph sandbox [sandbox]
        agent_sandbox["agent.sandbox"]:::crosslayer
        agent_sandbox_fs_fence["agent.sandbox.fs_fence"]:::crosslayer
        agent_sandbox_preset["agent.sandbox.preset"]
        agent_sandbox_shell_run["agent.sandbox.shell_run"]
        agent_sandbox_win_acl["agent.sandbox.win_acl"]:::crosslayer
        agent_sandbox_win_token["agent.sandbox.win_token"]
    end
    subgraph security [security]
        agent_security["agent.security"]:::crosslayer
        agent_security_actor_matrix["agent.security.actor_matrix"]:::crosslayer
        agent_security_alerts["agent.security.alerts"]:::crosslayer
        agent_security_approval_guard["agent.security.approval_guard"]:::crosslayer
        agent_security_approval_session["agent.security.approval_session"]:::crosslayer
        agent_security_governance_bridge["agent.security.governance_bridge"]:::crosslayer
        agent_security_identity["agent.security.identity"]:::crosslayer
        agent_security_pii["agent.security.pii"]:::crosslayer
        agent_security_service_account["agent.security.service_account"]
        agent_security_tenant["agent.security.tenant"]:::crosslayer
    end
    subgraph self_healing [self_healing]
        agent_self_healing["agent.self_healing"]:::crosslayer
        agent_self_healing_levels["agent.self_healing.levels"]:::crosslayer
        agent_self_healing_policy["agent.self_healing.policy"]:::crosslayer
        agent_self_healing_release_bundle["agent.self_healing.release_bundle"]
        agent_self_healing_saga["agent.self_healing.saga"]:::crosslayer
        agent_self_healing_watchdog_singleton["agent.self_healing.watchdog_singleton"]
    end
    subgraph server_routes [server_routes]
        agent_server_routes["agent.server_routes"]
        agent_server_routes__errors["agent.server_routes._errors"]:::crosslayer
        agent_server_routes_observability["agent.server_routes.observability"]
        agent_server_routes_routes_agent_lines["agent.server_routes.routes_agent_lines"]
        agent_server_routes_routes_approval["agent.server_routes.routes_approval"]:::crosslayer
        agent_server_routes_routes_ask["agent.server_routes.routes_ask"]
        agent_server_routes_routes_assets["agent.server_routes.routes_assets"]
        agent_server_routes_routes_background["agent.server_routes.routes_background"]
        agent_server_routes_routes_business_dashboard["agent.server_routes.routes_business_dashboard"]
        agent_server_routes_routes_capabilities["agent.server_routes.routes_capabilities"]
        agent_server_routes_routes_changes["agent.server_routes.routes_changes"]
        agent_server_routes_routes_dashboard["agent.server_routes.routes_dashboard"]
        agent_server_routes_routes_feedback["agent.server_routes.routes_feedback"]
        agent_server_routes_routes_goal["agent.server_routes.routes_goal"]
        agent_server_routes_routes_health["agent.server_routes.routes_health"]
        agent_server_routes_routes_knowledge["agent.server_routes.routes_knowledge"]
        agent_server_routes_routes_liveshare["agent.server_routes.routes_liveshare"]
        agent_server_routes_routes_llm_gate["agent.server_routes.routes_llm_gate"]
        agent_server_routes_routes_llm_monitor["agent.server_routes.routes_llm_monitor"]
        agent_server_routes_routes_logging["agent.server_routes.routes_logging"]
        agent_server_routes_routes_memory_import["agent.server_routes.routes_memory_import"]
        agent_server_routes_routes_memory_sessions["agent.server_routes.routes_memory_sessions"]
        agent_server_routes_routes_plan_mode["agent.server_routes.routes_plan_mode"]
        agent_server_routes_routes_process_distill["agent.server_routes.routes_process_distill"]
        agent_server_routes_routes_replay["agent.server_routes.routes_replay"]
        agent_server_routes_routes_semantic_config["agent.server_routes.routes_semantic_config"]
        agent_server_routes_routes_session_import["agent.server_routes.routes_session_import"]
        agent_server_routes_routes_session_insight["agent.server_routes.routes_session_insight"]
        agent_server_routes_routes_session_search["agent.server_routes.routes_session_search"]
        agent_server_routes_routes_settings["agent.server_routes.routes_settings"]
        agent_server_routes_routes_skills_mgmt["agent.server_routes.routes_skills_mgmt"]
        agent_server_routes_routes_subagent["agent.server_routes.routes_subagent"]
        agent_server_routes_routes_system_prompt["agent.server_routes.routes_system_prompt"]
        agent_server_routes_routes_takeaway["agent.server_routes.routes_takeaway"]
        agent_server_routes_routes_tasks["agent.server_routes.routes_tasks"]
        agent_server_routes_routes_ui_guard["agent.server_routes.routes_ui_guard"]
        agent_server_routes_routes_ui_panels["agent.server_routes.routes_ui_panels"]
        agent_server_routes_routes_units["agent.server_routes.routes_units"]
        agent_server_routes_routes_visual_workflows["agent.server_routes.routes_visual_workflows"]
        agent_server_routes_routes_voice["agent.server_routes.routes_voice"]
        agent_server_routes_routes_work_mode["agent.server_routes.routes_work_mode"]
        agent_server_routes_routes_workflow_learning["agent.server_routes.routes_workflow_learning"]
        agent_server_routes_tracing_decorator["agent.server_routes.tracing_decorator"]
        agent_server_routes_tracing_middleware["agent.server_routes.tracing_middleware"]
    end
    subgraph settings [settings]
        agent_settings["agent.settings"]:::crosslayer
        agent_settings_bootstrap["agent.settings.bootstrap"]
        agent_settings_feature_flags["agent.settings.feature_flags"]
        agent_settings_masking["agent.settings.masking"]
        agent_settings_overrides["agent.settings.overrides"]:::crosslayer
        agent_settings_registry["agent.settings.registry"]:::crosslayer
        agent_settings_resolver["agent.settings.resolver"]:::crosslayer
        agent_settings_service["agent.settings.service"]:::crosslayer
        agent_settings_unlock["agent.settings.unlock"]:::crosslayer
    end
    subgraph skills_mgmt [skills_mgmt]
        agent_skills_mgmt["agent.skills_mgmt"]:::crosslayer
        agent_skills_mgmt_approval["agent.skills_mgmt.approval"]:::crosslayer
        agent_skills_mgmt_assessor["agent.skills_mgmt.assessor"]:::crosslayer
        agent_skills_mgmt_asset_collect["agent.skills_mgmt.asset_collect"]:::crosslayer
        agent_skills_mgmt_bm25_searcher["agent.skills_mgmt.bm25_searcher"]
        agent_skills_mgmt_capability_cards["agent.skills_mgmt.capability_cards"]:::crosslayer
        agent_skills_mgmt_categorizer["agent.skills_mgmt.categorizer"]:::crosslayer
        agent_skills_mgmt_claude_import["agent.skills_mgmt.claude_import"]:::crosslayer
        agent_skills_mgmt_cleanup["agent.skills_mgmt.cleanup"]:::crosslayer
        agent_skills_mgmt_cleanup_scheduler["agent.skills_mgmt.cleanup_scheduler"]
        agent_skills_mgmt_conflict_auto["agent.skills_mgmt.conflict_auto"]
        agent_skills_mgmt_context_injector["agent.skills_mgmt.context_injector"]
        agent_skills_mgmt_creator["agent.skills_mgmt.creator"]:::crosslayer
        agent_skills_mgmt_enhancer["agent.skills_mgmt.enhancer"]:::crosslayer
        agent_skills_mgmt_evaluator["agent.skills_mgmt.evaluator"]:::crosslayer
        agent_skills_mgmt_evolution_scheduler["agent.skills_mgmt.evolution_scheduler"]
        agent_skills_mgmt_exceptions["agent.skills_mgmt.exceptions"]:::crosslayer
        agent_skills_mgmt_executor["agent.skills_mgmt.executor"]
        agent_skills_mgmt_experience_index["agent.skills_mgmt.experience_index"]:::crosslayer
        agent_skills_mgmt_feedback_agent["agent.skills_mgmt.feedback_agent"]
        agent_skills_mgmt_few_shot_injector["agent.skills_mgmt.few_shot_injector"]
        agent_skills_mgmt_file_store["agent.skills_mgmt.file_store"]:::crosslayer
        agent_skills_mgmt_git_sync["agent.skills_mgmt.git_sync"]
        agent_skills_mgmt_index_cache["agent.skills_mgmt.index_cache"]
        agent_skills_mgmt_layered["agent.skills_mgmt.layered"]
        agent_skills_mgmt_learning_scheduler["agent.skills_mgmt.learning_scheduler"]
        agent_skills_mgmt_lifecycle["agent.skills_mgmt.lifecycle"]
        agent_skills_mgmt_lineage["agent.skills_mgmt.lineage"]:::crosslayer
        agent_skills_mgmt_loader["agent.skills_mgmt.loader"]:::crosslayer
        agent_skills_mgmt_log_archiver["agent.skills_mgmt.log_archiver"]:::crosslayer
        agent_skills_mgmt_mcp_adapter["agent.skills_mgmt.mcp_adapter"]
        agent_skills_mgmt_memory_abstractor["agent.skills_mgmt.memory_abstractor"]:::crosslayer
        agent_skills_mgmt_meta_editor["agent.skills_mgmt.meta_editor"]
        agent_skills_mgmt_models["agent.skills_mgmt.models"]:::crosslayer
        agent_skills_mgmt_native_functions["agent.skills_mgmt.native_functions"]:::crosslayer
        agent_skills_mgmt_negative_intent_detector["agent.skills_mgmt.negative_intent_detector"]
        agent_skills_mgmt_node_sandbox["agent.skills_mgmt.node_sandbox"]:::crosslayer
        agent_skills_mgmt_observability["agent.skills_mgmt.observability"]:::crosslayer
        agent_skills_mgmt_offline_evolver["agent.skills_mgmt.offline_evolver"]:::crosslayer
        agent_skills_mgmt_overlap_vector["agent.skills_mgmt.overlap_vector"]
        agent_skills_mgmt_precipitate["agent.skills_mgmt.precipitate"]
        agent_skills_mgmt_registry["agent.skills_mgmt.registry"]:::crosslayer
        agent_skills_mgmt_reranker["agent.skills_mgmt.reranker"]
        agent_skills_mgmt_review_gate["agent.skills_mgmt.review_gate"]
        agent_skills_mgmt_reviewer["agent.skills_mgmt.reviewer"]:::crosslayer
        agent_skills_mgmt_searcher["agent.skills_mgmt.searcher"]
        agent_skills_mgmt_service["agent.skills_mgmt.service"]:::crosslayer
        agent_skills_mgmt_skill_manager["agent.skills_mgmt.skill_manager"]:::crosslayer
        agent_skills_mgmt_skill_md_schema["agent.skills_mgmt.skill_md_schema"]
        agent_skills_mgmt_store["agent.skills_mgmt.store"]:::crosslayer
        agent_skills_mgmt_transform["agent.skills_mgmt.transform"]:::crosslayer
        agent_skills_mgmt_transform_apply["agent.skills_mgmt.transform.apply"]
        agent_skills_mgmt_transform_compare["agent.skills_mgmt.transform.compare"]
        agent_skills_mgmt_transform_facets["agent.skills_mgmt.transform.facets"]:::crosslayer
        agent_skills_mgmt_transform_jobs["agent.skills_mgmt.transform.jobs"]:::crosslayer
        agent_skills_mgmt_transform_learning["agent.skills_mgmt.transform.learning"]
        agent_skills_mgmt_transform_queue["agent.skills_mgmt.transform.queue"]:::crosslayer
        agent_skills_mgmt_transform_reconcile["agent.skills_mgmt.transform.reconcile"]
        agent_skills_mgmt_transform_register["agent.skills_mgmt.transform.register"]:::crosslayer
        agent_skills_mgmt_transform_rewrite["agent.skills_mgmt.transform.rewrite"]:::crosslayer
        agent_skills_mgmt_vector_adapter["agent.skills_mgmt.vector_adapter"]
    end
    subgraph subagent [subagent]
        agent_subagent["agent.subagent"]:::crosslayer
        agent_subagent_assembly["agent.subagent.assembly"]:::crosslayer
        agent_subagent_autonomy_gate["agent.subagent.autonomy_gate"]:::crosslayer
        agent_subagent_barrier["agent.subagent.barrier"]:::crosslayer
        agent_subagent_bundle["agent.subagent.bundle"]:::crosslayer
        agent_subagent_callback_channel["agent.subagent.callback_channel"]:::crosslayer
        agent_subagent_callback_outbox["agent.subagent.callback_outbox"]
        agent_subagent_capabilities["agent.subagent.capabilities"]:::crosslayer
        agent_subagent_channel["agent.subagent.channel"]:::crosslayer
        agent_subagent_cognitive_lessons["agent.subagent.cognitive_lessons"]
        agent_subagent_cognitive_loop["agent.subagent.cognitive_loop"]
        agent_subagent_collection["agent.subagent.collection"]
        agent_subagent_container["agent.subagent.container"]:::crosslayer
        agent_subagent_container_backend["agent.subagent.container_backend"]
        agent_subagent_credentials["agent.subagent.credentials"]:::crosslayer
        agent_subagent_default_tools["agent.subagent.default_tools"]:::crosslayer
        agent_subagent_delegation["agent.subagent.delegation"]:::crosslayer
        agent_subagent_delegation_history["agent.subagent.delegation_history"]:::crosslayer
        agent_subagent_dependencies["agent.subagent.dependencies"]:::crosslayer
        agent_subagent_executor["agent.subagent.executor"]:::crosslayer
        agent_subagent_fork_context["agent.subagent.fork_context"]:::crosslayer
        agent_subagent_lifecycle["agent.subagent.lifecycle"]:::crosslayer
        agent_subagent_llm_factory["agent.subagent.llm_factory"]:::crosslayer
        agent_subagent_local_inference["agent.subagent.local_inference"]:::crosslayer
        agent_subagent_mechanical["agent.subagent.mechanical"]:::crosslayer
        agent_subagent_memory_broker["agent.subagent.memory_broker"]:::crosslayer
        agent_subagent_memory_quota["agent.subagent.memory_quota"]
        agent_subagent_observability["agent.subagent.observability"]
        agent_subagent_offline_pack["agent.subagent.offline_pack"]:::crosslayer
        agent_subagent_offline_pack_build["agent.subagent.offline_pack_build"]:::crosslayer
        agent_subagent_operation_rules["agent.subagent.operation_rules"]
        agent_subagent_peer_local_handler["agent.subagent.peer_local_handler"]
        agent_subagent_peers["agent.subagent.peers"]:::crosslayer
        agent_subagent_persistence["agent.subagent.persistence"]
        agent_subagent_readonly_policy["agent.subagent.readonly_policy"]:::crosslayer
        agent_subagent_resume["agent.subagent.resume"]:::crosslayer
        agent_subagent_role_prompt_library["agent.subagent.role_prompt_library"]:::crosslayer
        agent_subagent_role_prompt_templates["agent.subagent.role_prompt_templates"]
        agent_subagent_role_templates["agent.subagent.role_templates"]:::crosslayer
        agent_subagent_rounds["agent.subagent.rounds"]:::crosslayer
        agent_subagent_runs["agent.subagent.runs"]:::crosslayer
        agent_subagent_runtime_tool_decls["agent.subagent.runtime_tool_decls"]
        agent_subagent_sandbox["agent.subagent.sandbox"]:::crosslayer
        agent_subagent_scoped_memory_gate["agent.subagent.scoped_memory_gate"]
        agent_subagent_summarizer["agent.subagent.summarizer"]
        agent_subagent_takeaway["agent.subagent.takeaway"]
        agent_subagent_takeaway_backup["agent.subagent.takeaway_backup"]
        agent_subagent_takeaway_build["agent.subagent.takeaway_build"]:::crosslayer
        agent_subagent_takeaway_catalog["agent.subagent.takeaway_catalog"]
        agent_subagent_task_board["agent.subagent.task_board"]:::crosslayer
        agent_subagent_templates["agent.subagent.templates"]
        agent_subagent_tool_loop["agent.subagent.tool_loop"]
        agent_subagent_toolset["agent.subagent.toolset"]:::crosslayer
    end
    subgraph task_planner [task_planner]
        agent_task_planner_dag["agent.task_planner.dag"]
        agent_task_planner_enhanced_dag["agent.task_planner.enhanced_dag"]
        agent_task_planner_enhanced_planner["agent.task_planner.enhanced_planner"]
        agent_task_planner_observability["agent.task_planner.observability"]
        agent_task_planner_planner["agent.task_planner.planner"]
    end
    subgraph tasks [tasks]
        agent_tasks["agent.tasks"]:::crosslayer
        agent_tasks_hooks["agent.tasks.hooks"]
        agent_tasks_service["agent.tasks.service"]
    end
    subgraph tools [tools]
        agent_tools["agent.tools"]:::crosslayer
        agent_tools_ask_tools["agent.tools.ask_tools"]:::crosslayer
        agent_tools_browser_tools["agent.tools.browser_tools"]:::crosslayer
        agent_tools_code_tools["agent.tools.code_tools"]:::crosslayer
        agent_tools_collab_tools["agent.tools.collab_tools"]:::crosslayer
        agent_tools_core_tools["agent.tools.core_tools"]:::crosslayer
        agent_tools_db_tools["agent.tools.db_tools"]:::crosslayer
        agent_tools_discovery_service["agent.tools.discovery_service"]:::crosslayer
        agent_tools_docx_tools["agent.tools.docx_tools"]:::crosslayer
        agent_tools_ext_tools["agent.tools.ext_tools"]:::crosslayer
        agent_tools_extra_tools["agent.tools.extra_tools"]:::crosslayer
        agent_tools_fan_out_tools["agent.tools.fan_out_tools"]:::crosslayer
        agent_tools_file_tools["agent.tools.file_tools"]:::crosslayer
        agent_tools_file_tools_reg["agent.tools.file_tools_reg"]:::crosslayer
        agent_tools_git_tools["agent.tools.git_tools"]:::crosslayer
        agent_tools_goal_tools["agent.tools.goal_tools"]:::crosslayer
        agent_tools_governance["agent.tools.governance"]
        agent_tools_image_read_tools["agent.tools.image_read_tools"]:::crosslayer
        agent_tools_lint_tools["agent.tools.lint_tools"]:::crosslayer
        agent_tools_mcp_connector["agent.tools.mcp_connector"]
        agent_tools_mcp_resource_tools["agent.tools.mcp_resource_tools"]:::crosslayer
        agent_tools_notify_tools["agent.tools.notify_tools"]:::crosslayer
        agent_tools_observability["agent.tools.observability"]
        agent_tools_office_write_tools["agent.tools.office_write_tools"]:::crosslayer
        agent_tools_orchestration_tools["agent.tools.orchestration_tools"]:::crosslayer
        agent_tools_pdf_tools["agent.tools.pdf_tools"]:::crosslayer
        agent_tools_persistence["agent.tools.persistence"]:::crosslayer
        agent_tools_plan_mode_tools["agent.tools.plan_mode_tools"]:::crosslayer
        agent_tools_plan_tools["agent.tools.plan_tools"]:::crosslayer
        agent_tools_pptx_tools["agent.tools.pptx_tools"]:::crosslayer
        agent_tools_process_tools["agent.tools.process_tools"]:::crosslayer
        agent_tools_schedule_tools["agent.tools.schedule_tools"]:::crosslayer
        agent_tools_search_tools["agent.tools.search_tools"]:::crosslayer
        agent_tools_session_message_tools["agent.tools.session_message_tools"]:::crosslayer
        agent_tools_session_tools["agent.tools.session_tools"]:::crosslayer
        agent_tools_shell_tools["agent.tools.shell_tools"]:::crosslayer
        agent_tools_skill_node_tools["agent.tools.skill_node_tools"]:::crosslayer
        agent_tools_skill_tools["agent.tools.skill_tools"]:::crosslayer
        agent_tools_software_tools["agent.tools.software_tools"]:::crosslayer
        agent_tools_subagent_control["agent.tools.subagent_control"]:::crosslayer
        agent_tools_subagent_tools["agent.tools.subagent_tools"]:::crosslayer
        agent_tools_system_tools["agent.tools.system_tools"]:::crosslayer
        agent_tools_task_tools["agent.tools.task_tools"]:::crosslayer
        agent_tools_team_task_tools["agent.tools.team_task_tools"]:::crosslayer
        agent_tools_terminal_tools["agent.tools.terminal_tools"]:::crosslayer
        agent_tools_test_tools["agent.tools.test_tools"]:::crosslayer
        agent_tools_tool_generator["agent.tools.tool_generator"]:::crosslayer
        agent_tools_translate_research_tools["agent.tools.translate_research_tools"]:::crosslayer
        agent_tools_ui_guard_tools["agent.tools.ui_guard_tools"]:::crosslayer
        agent_tools_web_tools["agent.tools.web_tools"]:::crosslayer
        agent_tools_win_bash["agent.tools.win_bash"]
        agent_tools_workspace_env_tools["agent.tools.workspace_env_tools"]:::crosslayer
        agent_tools_workspace_tools["agent.tools.workspace_tools"]:::crosslayer
        agent_tools_worktree_tools["agent.tools.worktree_tools"]:::crosslayer
        agent_tools_xlsx_tools["agent.tools.xlsx_tools"]:::crosslayer
    end
    subgraph ui_guard [ui_guard]
        agent_ui_guard["agent.ui_guard"]:::crosslayer
        agent_ui_guard_engine["agent.ui_guard.engine"]
        agent_ui_guard_fixer["agent.ui_guard.fixer"]
        agent_ui_guard_models["agent.ui_guard.models"]
    end
    subgraph ui_panels [ui_panels]
        agent_ui_panels["agent.ui_panels"]:::crosslayer
        agent_ui_panels_data["agent.ui_panels.data"]
        agent_ui_panels_schema["agent.ui_panels.schema"]:::crosslayer
    end
    subgraph unknown [unknown]
        agent["agent"]
    end
    subgraph utils [utils]
        agent_utils["agent.utils"]:::crosslayer
        agent_utils_atomic_write["agent.utils.atomic_write"]:::crosslayer
        agent_utils_bucketing["agent.utils.bucketing"]:::crosslayer
        agent_utils_compatibility["agent.utils.compatibility"]:::crosslayer
        agent_utils_cross_process_lock["agent.utils.cross_process_lock"]:::crosslayer
        agent_utils_obs_hooks["agent.utils.obs_hooks"]:::crosslayer
        agent_utils_observability["agent.utils.observability"]
        agent_utils_paths["agent.utils.paths"]:::crosslayer
        agent_utils_perf_monitor["agent.utils.perf_monitor"]
        agent_utils_periodic_sampler["agent.utils.periodic_sampler"]:::crosslayer
        agent_utils_sensitive_data_filter["agent.utils.sensitive_data_filter"]:::crosslayer
        agent_utils_singleton_manager["agent.utils.singleton_manager"]:::crosslayer
        agent_utils_token_redactor["agent.utils.token_redactor"]:::crosslayer
    end
    subgraph verification [verification]
        agent_verification_output_validator["agent.verification.output_validator"]:::crosslayer
    end
    subgraph voice [voice]
        agent_voice["agent.voice"]:::crosslayer
    end
    subgraph web [web]
        agent_web["agent.web"]:::crosslayer
        agent_web_browser_agent["agent.web.browser_agent"]
        agent_web_http_client["agent.web.http_client"]:::crosslayer
        agent_web_observability["agent.web.observability"]
        agent_web_search["agent.web.search"]
    end
    subgraph workflow_engine [workflow_engine]
        agent_workflow_engine_builtin_rules["agent.workflow_engine.builtin_rules"]:::crosslayer
        agent_workflow_engine_engine["agent.workflow_engine.engine"]:::crosslayer
        agent_workflow_engine_matcher["agent.workflow_engine.matcher"]
        agent_workflow_engine_observability["agent.workflow_engine.observability"]
        agent_workflow_engine_registry["agent.workflow_engine.registry"]
    end
    subgraph workflow_learning [workflow_learning]
        agent_workflow_learning["agent.workflow_learning"]:::crosslayer
        agent_workflow_learning_compiler["agent.workflow_learning.compiler"]
        agent_workflow_learning_executor["agent.workflow_learning.executor"]
        agent_workflow_learning_generator["agent.workflow_learning.generator"]:::crosslayer
        agent_workflow_learning_governance["agent.workflow_learning.governance"]
        agent_workflow_learning_matcher["agent.workflow_learning.matcher"]:::crosslayer
        agent_workflow_learning_models["agent.workflow_learning.models"]:::crosslayer
        agent_workflow_learning_observability["agent.workflow_learning.observability"]
        agent_workflow_learning_repository["agent.workflow_learning.repository"]:::crosslayer
        agent_workflow_learning_retrieval["agent.workflow_learning.retrieval"]
        agent_workflow_learning_review["agent.workflow_learning.review"]:::crosslayer
        agent_workflow_learning_service["agent.workflow_learning.service"]:::crosslayer
        agent_workflow_learning_skill_converter["agent.workflow_learning.skill_converter"]:::crosslayer
        agent_workflow_learning_validator["agent.workflow_learning.validator"]:::crosslayer
    end
    agent_ab_testing --> agent_logging_utils
    agent_ab_testing -.-> agent_utils_bucketing
    agent_ab_testing -.-> agent_utils_singleton_manager
    agent_agent_prompt_tasks --> agent_schedule_rrule
    agent_agent_prompt_tasks --> agent_task_scheduler
    agent_agent_prompt_tasks --> agent_task_scheduler
    agent_agent_prompt_tasks --> agent_task_scheduler
    agent_agent_prompt_tasks --> agent_task_scheduler
    agent_agent_prompt_tasks --> agent_task_scheduler
    agent_agent_prompt_tasks --> agent_task_scheduler
    agent_alarms --> agent_alarms_store
    agent_alarms_api --> agent_alarms_store
    agent_alarms_api -.-> agent_api_envelope
    agent_alarms_api -.-> agent_server_auth
    agent_alarms_api --> agent_alarms
    agent_alarms_api -.-> agent_learning_perception_cycle
    agent_alarms_api -.-> agent_monitoring
    agent_alarms_api --> agent_alarms_notify
    agent_alarms_api -.-> agent_monitoring_ci_status
    agent_alarms_api -.-> agent_monitoring_coverage_gaps
    agent_alarms_api --> agent_alarms
    agent_alarms_api --> agent_alarms_collector
    agent_alarms_api --> agent_alarms
    agent_alarms_api --> agent_alarms
    agent_alarms_api --> agent_alarms_collector
    agent_alarms_api --> agent_alarms_samples
    agent_alarms_api --> agent_alarms
    agent_alarms_collector --> agent_alarms
    agent_alarms_collector --> agent_alarms_sources
    agent_alarms_collector --> agent_alarms_store
    agent_alarms_collector -.-> agent_maintenance
    agent_alarms_collector -.-> agent_monitoring_dependency_probe
    agent_alarms_collector -.-> agent_extensions_channel_health
    agent_alarms_collector -.-> agent_health_storage
    agent_alarms_collector -.-> agent_monitoring
    agent_alarms_collector --> agent_alarms
    agent_alarms_collector --> agent_alarms_samples
    agent_alarms_collector --> agent_alarms_rules
    agent_alarms_collector -.-> agent_utils_singleton_manager
    agent_alarms_collector -.-> agent_task_scheduler
    agent_alarms_collector -.-> agent_extensions_channel_health
    agent_alarms_collector -.-> agent_extensions_channels_installer
    agent_alarms_collector -.-> agent_extensions_store
    agent_alarms_collector -.-> agent_monitoring
    agent_alarms_collector -.-> agent_audit_chain
    agent_alarms_collector --> agent_alarms
    agent_alarms_collector --> agent_alarms
    agent_alarms_notify -.-> agent_extensions_channel_bridge
    agent_alarms_notify --> agent_alarms_store
    agent_alarms_notify -.-> agent_extensions_channels_installer
    agent_alarms_notify -.-> agent_extensions_store
    agent_alarms_promql --> agent_alarms_samples
    agent_alarms_rules --> agent_alarms_promql
    agent_alarms_rules --> agent_alarms_samples
    agent_alarms_samples -.-> agent_monitoring_business_metrics
    agent_alarms_samples --> agent_alarms_prometheus_source
    agent_alarms_sources -.-> agent_skills_mgmt_approval
    agent_alarms_sources -.-> agent_context
    agent_api_gateway --> agent_rate_limiter
    agent_api_gateway -.-> agent_monitoring_tracing
    agent_api_gateway -.-> agent_utils_singleton_manager
    agent_api_gateway_flask --> agent_api_gateway
    agent_async_executor -.-> agent_tools
    agent_async_executor -.-> agent_utils_singleton_manager
    agent_async_executor --> agent_tool_gate
    agent_async_executor --> agent_tool_gate
    agent_audit_chain --> agent_audit_seq_journal
    agent_audit_chain -.-> agent_utils_cross_process_lock
    agent_audit_chain -.-> agent_utils_cross_process_lock
    agent_audit_facade --> agent_audit_chain
    agent_audit_facade -.-> agent_logging_utils
    agent_audit_logger -.-> agent_observability_tracer
    agent_audit_logger -.-> agent_logging_utils
    agent_audit_logger --> agent_audit_chain
    agent_audit_logger --> agent_audit_facade
    agent_audit_logger --> agent_audit_migration
    agent_audit_migration --> agent_audit_chain
    agent_audit_migration --> agent_audit_facade
    agent_audit_observability -.-> agent_logging_utils
    agent_audit_observability -.-> agent_monitoring_business_metrics
    agent_audit_ui_middleware --> agent_audit_chain
    agent_audit_ui_middleware --> agent_audit_facade
    agent_audit_ui_middleware --> agent_audit_facade
    agent_audit_ui_middleware -.-> agent_security_identity
    agent_audit_ui_middleware -.-> agent_security_pii
    agent_audit_ui_middleware --> agent_audit_facade
    agent_auto_tuner --> agent_logging_utils
    agent_auto_tuner -.-> agent_utils_singleton_manager
    agent_auto_tuner -.-> agent_evolution_injector
    agent_auto_tuner -.-> agent_evolution_injector
    agent_auto_tuner -.-> agent_evolution_injector
    agent_auto_tuner -.-> agent_evolution_injector
    agent_autonomy -.-> agent_lines_models
    agent_behavior_controller --> agent_logging_utils
    agent_browser_remote -.-> agent_guardrails_ssrf_guard
    agent_build_info -.-> agent_utils
    agent_caching_multi_level_cache -.-> agent_logging_utils
    agent_caching_multi_level_cache -.-> agent_monitoring_observability_config
    agent_caching_observability -.-> agent_logging_utils
    agent_caching_observability -.-> agent_monitoring_business_metrics
    agent_capregistry_invoke -.-> agent_monitoring_business_metrics
    agent_capregistry_invoke -.-> agent_tool_gate
    agent_capregistry_invoke -.-> agent_tools
    agent_capregistry_invoke -.-> agent_tool_gate
    agent_capregistry_loader -.-> agent_utils
    agent_capregistry_loader --> agent
    agent_capregistry_loader --> agent
    agent_capregistry_loader -.-> agent_web_http_client
    agent_capregistry_loader -.-> agent_web_http_client
    agent_capregistry_loader -.-> agent_circuit_breaker
    agent_capregistry_loader -.-> agent_guardrails
    agent_capregistry_loader -.-> agent_guardrails_egress_guard
    agent_capregistry_pruning -.-> agent_lines_models
    agent_capregistry_pruning -.-> agent_lines_models
    agent_capregistry_pruning -.-> agent_lines_models
    agent_capregistry_pruning -.-> agent_lines_models
    agent_capregistry_skillsearch -.-> agent_skills_mgmt_loader
    agent_capregistry_toolset_hash -.-> agent_lines_models
    agent_capregistry_view -.-> agent_lines_models
    agent_capregistry_view --> agent
    agent_capregistry_view --> agent
    agent_cognitive --> agent_cognitive_loop
    agent_cognitive --> agent_cognitive_reflection
    agent_cognitive --> agent_cognitive_knowledge
    agent_cognitive --> agent_cognitive_actor_critic
    agent_cognitive --> agent_cognitive_debate
    agent_cognitive_actor_critic -.-> agent_logging_utils
    agent_cognitive_critic -.-> agent_monitoring_tracing
    agent_cognitive_critic -.-> agent_circuit_breaker
    agent_cognitive_critic -.-> agent_graceful_degrade
    agent_cognitive_critic -.-> agent_logging_utils
    agent_cognitive_critic -.-> agent_evolution_injector
    agent_cognitive_debate -.-> agent_logging_utils
    agent_cognitive_failure_analysis -.-> agent_logging_utils
    agent_cognitive_failure_analysis -.-> agent_utils_singleton_manager
    agent_cognitive_failure_collector --> agent_cognitive_failure_analysis
    agent_cognitive_failure_collector -.-> agent_logging_utils
    agent_cognitive_failure_collector -.-> agent_utils_singleton_manager
    agent_cognitive_logging_integration --> agent_cognitive_failure_collector
    agent_cognitive_loop --> agent_cognitive_reflection
    agent_cognitive_loop --> agent_cognitive_knowledge
    agent_cognitive_loop --> agent_cognitive_actor_critic
    agent_cognitive_loop --> agent_cognitive_debate
    agent_cognitive_loop -.-> agent_logging_utils
    agent_cognitive_observability -.-> agent_logging_utils
    agent_cognitive_observability -.-> agent_monitoring_business_metrics
    agent_cognitive_prompt_optimizer -.-> agent_skills_mgmt_evaluator
    agent_cognitive_prompt_optimizer -.-> agent_skills_mgmt_lineage
    agent_cognitive_prompt_optimizer --> agent_cognitive_failure_bucket
    agent_cognitive_prompt_optimizer -.-> agent_logging_utils
    agent_cognitive_prompt_optimizer -.-> agent_skills_mgmt_observability
    agent_cognitive_prompt_optimizer -.-> agent_skills_mgmt_observability
    agent_cognitive_prompt_optimizer -.-> agent_skills_mgmt_observability
    agent_cognitive_reflection -.-> agent_logging_utils
    agent_cognitive_reflection -.-> agent_monitoring_observability_config
    agent_collab_git_activity -.-> agent_utils
    agent_compression_tools --> agent_logging_utils
    agent_compression_tools -.-> agent_sandbox_fs_fence
    agent_compression_tools --> agent_system_tools
    agent_compression_tools --> agent_system_tools
    agent_config_etcd_config_client -.-> agent_logging_utils
    agent_config_etcd_config_client -.-> agent_orchestrator_orchestrator
    agent_config_etcd_config_client -.-> agent_orchestrator_orchestrator
    agent_config_etcd_config_client -.-> agent_monitoring_metrics
    agent_config_etcd_config_client -.-> agent_error_handler
    agent_config_etcd_config_client -.-> agent_orchestrator_orchestrator
    agent_config_etcd_config_client -.-> agent_orchestrator_orchestrator
    agent_context_assembler -.-> agent_guardrails_foreign_taint
    agent_context_assembler -.-> agent_guardrails_instruction_data
    agent_context_assembler -.-> agent_guardrails_foreign_taint
    agent_context_checkpoint -.-> agent_utils
    agent_context_checkpoint --> agent_context_session_bind
    agent_context_cot_translate --> agent_context
    agent_context_goal --> agent_context
    agent_context_goal --> agent_context
    agent_context_goal --> agent_context
    agent_context_in_turn_budget --> agent_context_window_policy
    agent_context_in_turn_budget --> agent_context_window_policy
    agent_context_rollover --> agent_context
    agent_context_rollover --> agent_context
    agent_context_rollover -.-> agent_audit_facade
    agent_context_rollover --> agent_context
    agent_context_rollover --> agent_context
    agent_context_rollover -.-> agent_tools
    agent_context_rollover -.-> agent_tools
    agent_context_session_bind -.-> agent_observability_trace_v2
    agent_context_session_insight -.-> agent_llm_monitor
    agent_context_session_title -.-> agent_env_config_manager
    agent_context_spill --> agent_context_image_offload
    agent_context_work_mode --> agent_context
    agent_context_work_mode -.-> agent_tools
    agent_data_observability -.-> agent_logging_utils
    agent_data_observability -.-> agent_monitoring_business_metrics
    agent_data_analytics --> agent_logging_utils
    agent_data_analytics -.-> agent_monitoring_observability_config
    agent_descriptors_backfill -.-> agent_digestion
    agent_descriptors_bridge --> agent_descriptors_registry
    agent_descriptors_bridge -.-> agent_skills_mgmt_store
    agent_descriptors_registry -.-> agent_audit
    agent_diff_tools --> agent_logging_utils
    agent_diff_tools --> agent_system_tools
    agent_digestion_capability -.-> agent_descriptors_bridge
    agent_digestion_capability -.-> agent_descriptors_registry
    agent_digestion_case_cost -.-> agent_observability_events
    agent_digestion_case_cost -.-> agent_observability_utc
    agent_digestion_case_cost -.-> agent_observability_events
    agent_digestion_case_cost -.-> agent_observability_events
    agent_digestion_case_cost -.-> agent_observability_events
    agent_digestion_cases -.-> agent_descriptors_registry
    agent_digestion_cleaning -.-> agent_descriptors_bridge
    agent_digestion_gate -.-> agent_observability_events
    agent_digestion_gate -.-> agent_audit_facade
    agent_digestion_gate -.-> agent_observability_trace_v2
    agent_digestion_gate -.-> agent_task_scheduler
    agent_digestion_gate -.-> agent_descriptors_registry
    agent_digestion_gate -.-> agent_monitoring_cost_brake
    agent_digestion_generation -.-> agent_workflow_learning_skill_converter
    agent_digestion_generation -.-> agent_process_distill_solidify
    agent_digestion_generation -.-> agent_process_distill_models
    agent_digestion_generation -.-> agent_process_distill_models
    agent_digestion_generation -.-> agent_process_distill_solidify
    agent_digestion_generation -.-> agent_workflow_learning_models
    agent_digestion_generation -.-> agent_process_distill_solidify
    agent_digestion_generation -.-> agent_skills_mgmt_file_store
    agent_digestion_internalize -.-> agent_audit_facade
    agent_digestion_internalize -.-> agent_observability_utc
    agent_digestion_internalize -.-> agent_skills_mgmt_approval
    agent_digestion_internalize -.-> agent_security_approval_guard
    agent_digestion_internalize -.-> agent_observability_events
    agent_digestion_internalize -.-> agent_audit_facade
    agent_digestion_internalize -.-> agent_monitoring_cost_brake
    agent_digestion_internalize -.-> agent_observability_trace_v2
    agent_digestion_internalize -.-> agent_descriptors_registry
    agent_digestion_internalize -.-> agent_task_scheduler
    agent_digestion_isolation -.-> agent_utils
    agent_digestion_isolation -.-> agent_subagent_sandbox
    agent_digestion_judge_runtime -.-> agent_monitoring_cost_brake
    agent_digestion_judge_runtime -.-> agent_observability
    agent_digestion_judge_runtime -.-> agent_observability_model_degrade
    agent_digestion_judge_runtime -.-> agent_observability_events
    agent_digestion_probe -.-> agent_self_healing_levels
    agent_digestion_probe -.-> agent_audit_facade
    agent_digestion_probe -.-> agent_task_scheduler
    agent_digestion_real_capture -.-> agent_tools_file_tools
    agent_digestion_real_capture -.-> agent_tools_shell_tools
    agent_digestion_real_capture -.-> agent_tools_file_tools
    agent_digestion_real_capture -.-> agent_observability_trace_v2
    agent_digestion_real_capture -.-> agent_observability_trace_v2
    agent_digestion_resolutions -.-> agent_audit_facade
    agent_digestion_service -.-> agent_observability_trace_v2
    agent_digestion_service -.-> agent_descriptors_registry
    agent_digestion_service -.-> agent_observability_events
    agent_digestion_shadow -.-> agent_safe_paths
    agent_digestion_shadow -.-> agent_monitoring_cost_brake
    agent_digestion_shadow -.-> agent_observability_events
    agent_digestion_shadow -.-> agent_audit_facade
    agent_digestion_shadow -.-> agent_model_router_adapters
    agent_digestion_stage -.-> agent_descriptors_stage_contract
    agent_digestion_stage -.-> agent_descriptors_registry
    agent_digestion_stage -.-> agent_descriptors_bridge
    agent_digestion_stage -.-> agent_observability_events
    agent_digestion_stage -.-> agent_audit_facade
    agent_digestion_stage -.-> agent_audit_facade
    agent_digestion_takeover -.-> agent_self_healing_levels
    agent_digestion_takeover -.-> agent_audit_facade
    agent_digestion_takeover -.-> agent_observability_events
    agent_digestion_takeover -.-> agent_observability_trace_v2
    agent_digestion_takeover -.-> agent_observability_trace_v2
    agent_digital_life --> agent_logging_utils
    agent_digital_life -.-> agent_orchestrator
    agent_digital_life -.-> agent_monitoring
    agent_digital_life --> agent_system_prompt_manager
    agent_digital_life --> agent_system_prompt_manager
    agent_digital_life_persona --> agent_logging_utils
    agent_digital_life_persona --> agent_behavior_controller
    agent_digital_life_persona --> agent_tools_prompt_guard
    agent_digital_life_persona -.-> agent_skills_mgmt_registry
    agent_digital_life_persona -.-> agent_skills_mgmt_registry
    agent_digital_life_persona -.-> agent_lines_integration
    agent_digital_life_persona -.-> agent_skills_mgmt_registry
    agent_digital_life_persona -.-> agent_skills_mgmt
    agent_digital_life_persona -.-> agent_tools
    agent_digital_life_persona --> agent_performance_monitor
    agent_digital_life_persona -.-> agent_skills_mgmt_registry
    agent_digital_life_persona -.-> agent_extensions_store
    agent_digital_life_persona -.-> agent_extensions_base
    agent_digital_life_persona --> agent_state_manager
    agent_digital_life_persona --> agent_state_manager
    agent_digital_life_persona -.-> agent_skills_mgmt_registry
    agent_digital_life_state --> agent_state_manager
    agent_digital_life_state --> agent_logging_utils
    agent_digital_life_state --> agent_p6_snapshot
    agent_digital_life_state -.-> agent_memory_topic_policy
    agent_digital_life_state --> agent_p6_snapshot
    agent_digital_life_state --> agent_behavior_controller
    agent_disaster_recovery -.-> agent_utils_singleton_manager
    agent_dsml_adapter -.-> agent_tools
    agent_dsml_adapter -.-> agent_tools
    agent_env_config_manager --> agent_logging_utils
    agent_env_config_manager -.-> agent_utils_cross_process_lock
    agent_env_config_manager -.-> agent_monitoring_observability_config
    agent_env_config_manager -.-> agent_audit
    agent_error_handler --> agent_logging_utils
    agent_error_handler --> agent_circuit_breaker
    agent_error_handler --> agent_circuit_breaker
    agent_error_handler --> agent_circuit_breaker
    agent_error_handler -.-> agent_monitoring_observability_config
    agent_error_handler -.-> agent_monitoring_metrics
    agent_error_handler -.-> agent_monitoring_observability_config
    agent_error_handler -.-> agent_monitoring_observability_config
    agent_error_handler --> agent_timeout_budget
    agent_error_handler -.-> agent_monitoring_metrics
    agent_error_handler -.-> agent_monitoring_metrics
    agent_error_reporting_config -.-> agent_monitoring_tracing
    agent_eval --> agent_eval_anchor
    agent_eval --> agent_eval_cases
    agent_eval --> agent_eval_checkers
    agent_eval --> agent_eval_runner
    agent_eval --> agent_eval_solvers
    agent_eval_anchor --> agent_eval_cases
    agent_eval_baseline --> agent_eval_anchor
    agent_eval_baseline --> agent_eval_cases
    agent_eval_baseline --> agent_eval_metrics
    agent_eval_baseline --> agent_eval_runner
    agent_eval_baseline -.-> agent_observability
    agent_eval_baseline -.-> agent_digestion_shadow
    agent_eval_baseline -.-> agent_observability
    agent_eval_calibration --> agent_eval_anchor
    agent_eval_calibration -.-> agent_observability
    agent_eval_calibration -.-> agent_observability_events
    agent_eval_cases --> agent_eval_checkers
    agent_eval_cases --> agent_eval_checkers
    agent_eval_metrics -.-> agent_observability
    agent_eval_metrics -.-> agent_observability
    agent_eval_metrics -.-> agent_observability_events
    agent_eval_metrics -.-> agent_feedback
    agent_eval_metrics -.-> agent_subagent_mechanical
    agent_eval_metrics -.-> agent_descriptors_registry
    agent_eval_metrics -.-> agent_digestion_shadow
    agent_eval_prompt_ablation -.-> agent_system_prompt_config
    agent_eval_prompt_ablation -.-> agent_system_prompt_config
    agent_eval_prompt_ablation -.-> agent_system_prompt_config
    agent_eval_prompt_ablation -.-> agent_system_prompt_config
    agent_eval_prompt_ablation -.-> agent_system_prompt_manager
    agent_eval_prompt_ablation -.-> agent_prompt_tiers
    agent_eval_runner --> agent_eval_anchor
    agent_eval_runner --> agent_eval_cases
    agent_eval_runner --> agent_eval_checkers
    agent_eval_runner --> agent_eval_solvers
    agent_eval_solvers --> agent_eval_checkers
    agent_eval_solvers --> agent_eval_cases
    agent_evolution_injector -.-> agent_utils_singleton_manager
    agent_experience_cli -.-> agent_skills_mgmt_experience_index
    agent_experience_cli_evaluate -.-> agent_skills_mgmt_experience_index
    agent_experience_cli_extract --> agent
    agent_experience_cli_ingest -.-> agent_skills_mgmt_experience_index
    agent_experience_cli_ingest -.-> agent_audit_facade
    agent_experience_cli_inspect -.-> agent_skills_mgmt_experience_index
    agent_experience_cli_trae_md --> agent
    agent_extensions --> agent_extensions_base
    agent_extensions --> agent_extensions_manager
    agent_extensions --> agent_extensions_store
    agent_extensions_base -.-> agent_logging_utils
    agent_extensions_channel_bridge -.-> agent_logging_utils
    agent_extensions_channel_bridge --> agent_extensions_channels_installer
    agent_extensions_channel_bridge --> agent_extensions_channels_installer
    agent_extensions_channel_bridge --> agent_extensions_store
    agent_extensions_channel_bridge --> agent_extensions_channels_installer
    agent_extensions_channel_bridge --> agent_extensions_store
    agent_extensions_channel_env_bridge -.-> agent_env_config_manager
    agent_extensions_channel_env_bridge -.-> agent_env_config_manager
    agent_extensions_channel_env_bridge -.-> agent_env_config_manager
    agent_extensions_channel_env_bridge -.-> agent_audit_facade
    agent_extensions_channels_installer --> agent_extensions_channel_env_bridge
    agent_extensions_channels_installer --> agent_extensions_base
    agent_extensions_channels_installer --> agent_extensions_installer
    agent_extensions_channels_installer --> agent_extensions_store
    agent_extensions_channels_installer -.-> agent_logging_utils
    agent_extensions_channels_installer --> agent_extensions_channel_health
    agent_extensions_channels_installer --> agent_extensions_channel_health
    agent_extensions_dependency_manager -.-> agent_monitoring_tracing
    agent_extensions_dependency_manager -.-> agent_logging_utils
    agent_extensions_dependency_manager -.-> agent_utils
    agent_extensions_installer -.-> agent_logging_utils
    agent_extensions_installer -.-> agent_utils
    agent_extensions_manager --> agent_extensions_base
    agent_extensions_manager --> agent_extensions_store
    agent_extensions_manager --> agent_extensions_skills_installer
    agent_extensions_manager --> agent_extensions_mcp_installer
    agent_extensions_manager --> agent_extensions_channels_installer
    agent_extensions_manager --> agent_extensions_plugins_installer
    agent_extensions_manager -.-> agent_logging_utils
    agent_extensions_market --> agent_extensions
    agent_extensions_market --> agent_extensions_base
    agent_extensions_market -.-> agent_logging_utils
    agent_extensions_market -.-> agent_guardrails
    agent_extensions_mcp_installer --> agent_extensions_base
    agent_extensions_mcp_installer --> agent_extensions_installer
    agent_extensions_mcp_installer --> agent_extensions_store
    agent_extensions_mcp_installer -.-> agent_logging_utils
    agent_extensions_mcp_installer -.-> agent_utils
    agent_extensions_observability -.-> agent_logging_utils
    agent_extensions_observability -.-> agent_monitoring_business_metrics
    agent_extensions_plugin_process -.-> agent_utils
    agent_extensions_plugins_installer --> agent_extensions_base
    agent_extensions_plugins_installer --> agent_extensions_installer
    agent_extensions_plugins_installer --> agent_extensions_store
    agent_extensions_plugins_installer -.-> agent_logging_utils
    agent_extensions_plugins_installer --> agent_extensions_plugin_process
    agent_extensions_plugins_installer --> agent_extensions_plugin_process
    agent_extensions_sandbox -.-> agent_monitoring_tracing
    agent_extensions_sandbox -.-> agent_logging_utils
    agent_extensions_sandbox -.-> agent_utils
    agent_extensions_security_check_skill --> agent_extensions_security_checker
    agent_extensions_security_check_skill -.-> agent_logging_utils
    agent_extensions_security_check_skill --> agent_extensions_security_checker
    agent_extensions_security_checker -.-> agent_logging_utils
    agent_extensions_security_checker -.-> agent_utils_singleton_manager
    agent_extensions_security_checker --> agent_extensions_base
    agent_extensions_skills_installer --> agent_extensions_base
    agent_extensions_skills_installer --> agent_extensions_installer
    agent_extensions_skills_installer --> agent_extensions_store
    agent_extensions_skills_installer -.-> agent_logging_utils
    agent_extensions_skills_installer -.-> agent_skills_mgmt_registry
    agent_extensions_skills_installer -.-> agent_skills_mgmt_registry
    agent_extensions_skills_installer -.-> agent_skills_mgmt_registry
    agent_extensions_skills_installer -.-> agent_skills_mgmt_registry
    agent_extensions_skills_installer -.-> agent_skills_mgmt_registry
    agent_extensions_skills_installer -.-> agent_skills_mgmt_registry
    agent_extensions_skills_installer -.-> agent_skills_mgmt_registry
    agent_extensions_store --> agent_extensions_base
    agent_extensions_store -.-> agent_logging_utils
    agent_feedback --> agent_logging_utils
    agent_feedback -.-> agent_utils_singleton_manager
    agent_feedback -.-> agent_cognitive_failure_analysis
    agent_feedback --> agent_learning_metrics
    agent_git_worktree -.-> agent_utils
    agent_graceful_degrade -.-> agent_observability_model_degrade
    agent_guardrails_boundary_words -.-> agent_audit_facade
    agent_guardrails_boundary_words -.-> agent_audit_facade
    agent_guardrails_boundary_words -.-> agent_audit_facade
    agent_guardrails_capability_exposure -.-> agent_security
    agent_guardrails_egress_chain -.-> agent_policy_taint
    agent_guardrails_egress_chain -.-> agent_policy_taint
    agent_guardrails_egress_chain -.-> agent_observability_events
    agent_guardrails_egress_chain -.-> agent_policy_taint
    agent_guardrails_egress_chain -.-> agent_policy_egress
    agent_guardrails_egress_chain -.-> agent_circuit_breaker
    agent_guardrails_egress_chain -.-> agent_self_healing_levels
    agent_guardrails_egress_chain -.-> agent_audit_facade
    agent_guardrails_egress_chain -.-> agent_circuit_breaker
    agent_guardrails_egress_chain -.-> agent_observability_events
    agent_guardrails_egress_chain -.-> agent_observability_events
    agent_guardrails_egress_guard -.-> agent_policy_egress
    agent_guardrails_egress_guard --> agent_guardrails_egress_chain
    agent_guardrails_egress_guard -.-> agent_monitoring
    agent_guardrails_egress_guard -.-> agent_audit_facade
    agent_guardrails_egress_guard -.-> agent_policy_egress
    agent_guardrails_foreign_taint -.-> agent_audit_facade
    agent_guardrails_foreign_taint -.-> agent_audit_facade
    agent_guardrails_injection_defense --> agent_guardrails_foreign_taint
    agent_guardrails_injection_defense --> agent_guardrails_instruction_data
    agent_guardrails_injection_defense --> agent_guardrails_boundary_words
    agent_guardrails_injection_defense --> agent_guardrails_instruction_data
    agent_guardrails_injection_defense --> agent_guardrails_instruction_data
    agent_guardrails_injection_defense --> agent_guardrails_foreign_taint
    agent_guardrails_injection_defense --> agent_guardrails_instruction_data
    agent_guardrails_injection_defense --> agent_guardrails_capability_exposure
    agent_guardrails_injection_defense --> agent_guardrails_egress_chain
    agent_guardrails_injection_defense --> agent_guardrails_boundary_words
    agent_guardrails_injection_defense --> agent_guardrails_safe_render
    agent_guardrails_input_guard -.-> agent_logging_utils
    agent_guardrails_instruction_data --> agent_guardrails_foreign_taint
    agent_guardrails_instruction_data --> agent_guardrails_foreign_taint
    agent_guardrails_instruction_data --> agent_guardrails_foreign_taint
    agent_guardrails_instruction_data -.-> agent_audit_facade
    agent_guardrails_observability -.-> agent_logging_utils
    agent_guardrails_observability -.-> agent_monitoring_business_metrics
    agent_guardrails_output_guard -.-> agent_logging_utils
    agent_guardrails_output_schema -.-> agent_monitoring_tracing
    agent_guardrails_output_schema -.-> agent_circuit_breaker
    agent_guardrails_output_schema -.-> agent_graceful_degrade
    agent_guardrails_output_schema -.-> agent_logging_utils
    agent_guardrails_safe_render --> agent_guardrails_foreign_taint
    agent_guardrails_ssrf_guard -.-> agent_monitoring
    agent_guardrails_ssrf_guard -.-> agent_audit_facade
    agent_guardrails_untrusted_ingest -.-> agent_lines_models
    agent_guardrails_untrusted_ingest --> agent_guardrails_foreign_taint
    agent_guardrails_untrusted_ingest --> agent_guardrails_foreign_taint
    agent_guardrails_untrusted_ingest --> agent_guardrails_foreign_taint
    agent_handoff_handoff_generator -.-> agent_utils_token_redactor
    agent_handoff_handoff_generator -.-> agent_state_manager
    agent_health_assessor -.-> agent_logging_utils
    agent_health_collector --> agent_health_assessor
    agent_health_collector --> agent_health_probes
    agent_health_collector --> agent_health_storage
    agent_health_dashboard -.-> agent_api_envelope
    agent_health_dashboard --> agent_health_assessor
    agent_health_dashboard --> agent_health_probes
    agent_health_dashboard --> agent_health_storage
    agent_health_health_score -.-> agent_logging_utils
    agent_health_health_score -.-> agent_utils_singleton_manager
    agent_health_observability -.-> agent_logging_utils
    agent_health_observability -.-> agent_monitoring_business_metrics
    agent_health_probes -.-> agent_logging_utils
    agent_health_probes -.-> agent_monitoring_metrics
    agent_health_probes -.-> agent_monitoring_prometheus
    agent_health_probes -.-> agent_monitoring_prometheus
    agent_health_probes -.-> agent_feedback
    agent_health_probes -.-> agent_circuit_breaker
    agent_human_in_the_loop --> agent_human_in_the_loop_takeover_queue
    agent_human_in_the_loop_ethics -.-> agent_logging_utils
    agent_human_in_the_loop_hitl -.-> agent_logging_utils
    agent_human_in_the_loop_hitl -.-> agent_lines
    agent_human_in_the_loop_observability -.-> agent_logging_utils
    agent_human_in_the_loop_observability -.-> agent_monitoring_business_metrics
    agent_inbound_readonly --> agent_inbound_readonly_guard
    agent_inbound_readonly -.-> agent_tools
    agent_inbound_readonly_guard -.-> agent_response_workflows
    agent_inbound_telegram -.-> agent_audit
    agent_ingestion_adapters_base -.-> agent_skills_mgmt_claude_import
    agent_ingestion_adapters_base -.-> agent_skills_mgmt_asset_collect
    agent_ingestion_autobind -.-> agent_workflow_learning_models
    agent_ingestion_converter -.-> agent_skills_mgmt_reviewer
    agent_ingestion_drafts -.-> agent_skills_mgmt_transform_facets
    agent_ingestion_governance -.-> agent_state_manager
    agent_ingestion_governance -.-> agent_audit_facade
    agent_ingestion_governance -.-> agent_skills_mgmt_models
    agent_ingestion_register_draft -.-> agent_workflow_learning_models
    agent_ingestion_register_draft -.-> agent_workflow_learning_repository
    agent_ingestion_register_draft -.-> agent_skills_mgmt_service
    agent_ingestion_register_draft -.-> agent_skills_mgmt
    agent_ingestion_register_draft -.-> agent_state_manager
    agent_ingestion_register_draft -.-> agent_tools
    agent_ingestion_register_draft --> agent
    agent_ingestion_register_draft -.-> agent_state_manager
    agent_ingestion_register_draft -.-> agent_skills_mgmt_cleanup
    agent_ingestion_register_draft -.-> agent_state_manager
    agent_ingestion_remote -.-> agent_web_http_client
    agent_ingestion_remote -.-> agent_guardrails_ssrf_guard
    agent_ingestion_rewrite -.-> agent_state_manager
    agent_ingestion_service -.-> agent_state_manager
    agent_ingestion_service -.-> agent_skills_mgmt_file_store
    agent_ingestion_service -.-> agent_state_manager
    agent_ingestion_service -.-> agent_skills_mgmt_assessor
    agent_ingestion_service -.-> agent_skills_mgmt_assessor
    agent_ingestion_service -.-> agent_audit_facade
    agent_ingestion_service -.-> agent_descriptors_bridge
    agent_ingestion_service -.-> agent_digestion_stage
    agent_ingestion_service -.-> agent_skills_mgmt_transform
    agent_ingestion_service -.-> agent_skills_mgmt_models
    agent_ingestion_store_search -.-> agent_web_http_client
    agent_ingestion_toolbuild -.-> agent_tools_persistence
    agent_ingestion_toolbuild -.-> agent_tools_persistence
    agent_ingestion_toolbuild -.-> agent_tools_persistence
    agent_ingestion_toolbuild -.-> agent_tools_tool_generator
    agent_knowledge --> agent_knowledge_schema
    agent_knowledge --> agent_knowledge_lifecycle
    agent_knowledge --> agent_knowledge_logbook
    agent_knowledge --> agent_knowledge_links
    agent_knowledge --> agent_knowledge_card
    agent_knowledge --> agent_knowledge_index
    agent_knowledge --> agent_knowledge_link_cache
    agent_knowledge --> agent_knowledge_search
    agent_knowledge___main__ --> agent_knowledge_card
    agent_knowledge___main__ --> agent_knowledge_distill
    agent_knowledge___main__ --> agent_knowledge_index
    agent_knowledge___main__ --> agent_knowledge_links
    agent_knowledge___main__ --> agent_knowledge_audit_entry
    agent_knowledge___main__ --> agent_knowledge_audit_job
    agent_knowledge___main__ --> agent_knowledge_lint
    agent_knowledge___main__ --> agent_knowledge_conflict
    agent_knowledge___main__ --> agent_knowledge_skill_bridge
    agent_knowledge___main__ -.-> agent_skills_mgmt_store
    agent_knowledge_audit_entry --> agent_knowledge_audit_job
    agent_knowledge_audit_entry --> agent_knowledge_audit_job
    agent_knowledge_audit_entry --> agent_knowledge_lint
    agent_knowledge_audit_job --> agent_knowledge_lint
    agent_knowledge_audit_job --> agent_knowledge_logbook
    agent_knowledge_audit_job --> agent_knowledge_reporting
    agent_knowledge_batch_import --> agent_knowledge_card
    agent_knowledge_batch_import --> agent_knowledge_schema
    agent_knowledge_batch_import -.-> agent_topics
    agent_knowledge_batch_import -.-> agent_pdf_tools
    agent_knowledge_batch_import -.-> agent_office_docx_text
    agent_knowledge_batch_import -.-> agent_office_pptx_text
    agent_knowledge_batch_import -.-> agent_office_xlsx_text
    agent_knowledge_card --> agent_knowledge_index
    agent_knowledge_card --> agent_knowledge_lifecycle
    agent_knowledge_card --> agent_knowledge_light_loader
    agent_knowledge_card --> agent_knowledge_links
    agent_knowledge_card --> agent_knowledge_links_index
    agent_knowledge_card --> agent_knowledge_logbook
    agent_knowledge_card --> agent_knowledge_schema
    agent_knowledge_card -.-> agent_logging_utils
    agent_knowledge_card -.-> agent_topics
    agent_knowledge_conflict --> agent_knowledge_card
    agent_knowledge_conflict --> agent_knowledge_logbook
    agent_knowledge_convert --> agent_knowledge_schema
    agent_knowledge_convert -.-> agent_experience_cli_extract
    agent_knowledge_convert -.-> agent_experience_cli__common
    agent_knowledge_convert -.-> agent_experience_cli__common
    agent_knowledge_discuss --> agent_knowledge_ingest
    agent_knowledge_discuss --> agent_knowledge_logbook
    agent_knowledge_discuss --> agent_knowledge_observability
    agent_knowledge_discuss --> agent_knowledge_prompts
    agent_knowledge_distill --> agent_knowledge_card
    agent_knowledge_distill --> agent_knowledge_ingest
    agent_knowledge_distill --> agent_knowledge_logbook
    agent_knowledge_distill --> agent_knowledge_observability
    agent_knowledge_distill --> agent_knowledge_prompts
    agent_knowledge_distill --> agent_knowledge_schema
    agent_knowledge_distill -.-> agent_logging_utils
    agent_knowledge_distill -.-> agent_memory_topic_policy
    agent_knowledge_distill_feedback -.-> agent_cognitive_prompt_optimizer
    agent_knowledge_distill_feedback -.-> agent_feedback
    agent_knowledge_distill_feedback --> agent_knowledge_ingest
    agent_knowledge_index --> agent_knowledge_links
    agent_knowledge_index --> agent_knowledge_links_index
    agent_knowledge_index --> agent_knowledge_schema
    agent_knowledge_ingest -.-> agent_utils_cross_process_lock
    agent_knowledge_ingest -.-> agent_utils_sensitive_data_filter
    agent_knowledge_ingest -.-> agent_monitoring_observability_config
    agent_knowledge_link_cache --> agent_knowledge_links
    agent_knowledge_link_cache --> agent_knowledge_schema
    agent_knowledge_links --> agent_knowledge_schema
    agent_knowledge_links_index --> agent_knowledge_links
    agent_knowledge_lint --> agent_knowledge_index
    agent_knowledge_lint --> agent_knowledge_links
    agent_knowledge_reporting --> agent_knowledge_lint
    agent_knowledge_schema -.-> agent_topics
    agent_knowledge_search --> agent_knowledge_card
    agent_knowledge_search --> agent_knowledge_link_cache
    agent_knowledge_search --> agent_knowledge_schema
    agent_knowledge_search -.-> agent_topics
    agent_knowledge_search -.-> agent_utils_periodic_sampler
    agent_knowledge_search -.-> agent_logging_utils
    agent_knowledge_skill_bridge -.-> agent_skills_mgmt_creator
    agent_knowledge_skill_bridge -.-> agent_skills_mgmt_exceptions
    agent_knowledge_skill_bridge -.-> agent_skills_mgmt_reviewer
    agent_knowledge_skill_bridge -.-> agent_learning_metrics
    agent_knowledge_skill_bridge -.-> agent_skills_mgmt_store
    agent_knowledge_skill_bridge -.-> agent_skills_mgmt_creator
    agent_knowledge_skill_bridge --> agent_knowledge_card
    agent_knowledge_tools --> agent_knowledge_card
    agent_knowledge_tools --> agent_knowledge_observability
    agent_knowledge_tools --> agent_knowledge_workflow
    agent_knowledge_tools -.-> agent_logging_utils
    agent_knowledge_tools -.-> agent_tools
    agent_knowledge_tools -.-> agent_tools
    agent_knowledge_tools --> agent_knowledge_audit_entry
    agent_knowledge_tools --> agent_knowledge_card
    agent_knowledge_tools --> agent_knowledge_search
    agent_knowledge_tools -.-> agent_memory_topic_policy
    agent_knowledge_watcher --> agent_knowledge_ingest
    agent_knowledge_workflow --> agent_knowledge_card
    agent_knowledge_workflow --> agent_knowledge_discuss
    agent_knowledge_workflow --> agent_knowledge_distill
    agent_knowledge_workflow --> agent_knowledge_ingest
    agent_knowledge_workflow --> agent_knowledge_lint
    agent_knowledge_workflow --> agent_knowledge_logbook
    agent_knowledge_workflow --> agent_knowledge_schema
    agent_knowledge_workflow -.-> agent_logging_utils
    agent_knowledge_workflow -.-> agent_memory_topic_policy
    agent_lazy_loader -.-> agent_logging_utils
    agent_lazy_loader -.-> agent_utils_singleton_manager
    agent_lazy_loader__core -.-> agent_logging_utils
    agent_lazy_loader_observability -.-> agent_logging_utils
    agent_lazy_loader_observability -.-> agent_monitoring_business_metrics
    agent_lazy_loader_async -.-> agent_lazy_loader
    agent_lazy_loader_async -.-> agent_lazy_loader__core
    agent_lazy_loader_async --> agent_logging_utils
    agent_lazy_loader_async -.-> agent_utils_singleton_manager
    agent_learning_behavior_drift --> agent_learning_novelty_hooks
    agent_learning_behavior_drift -.-> agent_task_scheduler
    agent_learning_behavior_drift -.-> agent_task_scheduler
    agent_learning_perception_cycle --> agent_learning_novelty_hooks
    agent_learning_perception_cycle -.-> agent_task_scheduler
    agent_learning_perception_cycle -.-> agent_task_scheduler
    agent_learning_budget --> agent_circuit_breaker
    agent_learning_budget --> agent_rate_limiter
    agent_learning_budget -.-> agent_monitoring_metrics
    agent_learning_metrics -.-> agent_monitoring_metrics
    agent_learning_metrics -.-> agent_utils_singleton_manager
    agent_learning_metrics_api --> agent_learning_metrics
    agent_lines_assembler -.-> agent_capregistry_pruning
    agent_lines_assembler -.-> agent_capregistry_pruning
    agent_lines_assembler -.-> agent_capregistry_pruning
    agent_lines_assembler -.-> agent_capregistry_pruning
    agent_lines_assembler -.-> agent_capregistry_pruning
    agent_lines_assembler -.-> agent_capregistry_pruning
    agent_lines_callability -.-> agent_utils_paths
    agent_lines_callability --> agent_lines_location
    agent_lines_callability --> agent_lines_models
    agent_lines_callability --> agent_lines_models
    agent_lines_callability --> agent_lines_assembler
    agent_lines_callability --> agent_lines_models
    agent_lines_context_window --> agent_lines_registry
    agent_lines_integration --> agent
    agent_lines_location -.-> agent_utils_paths
    agent_lines_models -.-> agent_topics
    agent_lines_models --> agent_lines_context_window
    agent_lines_skillpack -.-> agent_skills_mgmt_registry
    agent_lines_skillpack -.-> agent_skills_mgmt_registry
    agent_llm_idle_gate --> agent
    agent_llm_monitor -.-> agent_monitoring_prometheus
    agent_llm_monitor --> agent_logging_utils
    agent_llm_monitor -.-> agent_utils_singleton_manager
    agent_llm_monitor --> agent
    agent_llm_monitor --> agent
    agent_llm_monitor --> agent
    agent_llm_monitor -.-> agent_observability_events
    agent_llm_monitor -.-> agent_context
    agent_llm_monitor -.-> agent_context
    agent_llm_monitor -.-> agent_monitoring_observability_config
    agent_llm_monitor --> agent
    agent_llm_monitor -.-> agent_monitoring
    agent_llm_monitor -.-> agent_observability
    agent_llm_monitor -.-> agent_observability
    agent_llm_monitor --> agent
    agent_llm_monitor --> agent
    agent_llm_monitor -.-> agent_utils_singleton_manager
    agent_llm_monitor -.-> agent_monitoring_observability_config
    agent_llm_monitor -.-> agent_observability
    agent_llm_monitor --> agent
    agent_llm_monitor --> agent_llm_idle_gate
    agent_llm_response_cache -.-> agent_caching_multi_level_cache
    agent_llm_response_cache --> agent_logging_utils
    agent_log_system_dashboard -.-> agent_logging_utils
    agent_log_system_formatter -.-> agent_logging_utils
    agent_log_system_handlers -.-> agent_logging_utils
    agent_log_system_handlers --> agent_log_system_formatter
    agent_log_system_handlers --> agent_log_system_emoji_map
    agent_log_system_handlers --> agent_log_system_safe_logger
    agent_log_system_introspection --> agent
    agent_log_system_introspection -.-> agent_common_stop_mixin
    agent_log_system_introspection -.-> agent_logging_utils
    agent_log_system_introspection -.-> agent_tool_calling
    agent_log_system_models -.-> agent_logging_utils
    agent_log_system_observability -.-> agent_logging_utils
    agent_log_system_observability -.-> agent_monitoring_business_metrics
    agent_log_system_optimized_storage -.-> agent_logging_utils
    agent_log_system_optimized_storage -.-> agent_utils_singleton_manager
    agent_log_system_safe_logger -.-> agent_utils_sensitive_data_filter
    agent_log_system_safe_logger -.-> agent_logging_utils
    agent_log_system_safe_logger -.-> agent_utils_singleton_manager
    agent_log_system_storage -.-> agent_logging_utils
    agent_logging_utils -.-> agent_utils_singleton_manager
    agent_logging_utils -.-> agent_utils
    agent_maintenance_observation_watch -.-> agent_context_window_policy
    agent_maintenance_observation_watch --> agent
    agent_maintenance_observation_watch -.-> agent_alarms_store
    agent_maintenance_observation_watch -.-> agent_task_scheduler
    agent_maintenance_zero_token_jobs -.-> agent_utils
    agent_maintenance_zero_token_jobs --> agent
    agent_maintenance_zero_token_jobs -.-> agent_memory_consolidation
    agent_mcp_executor -.-> agent_utils_singleton_manager
    agent_mcp_executor --> agent_tool_router
    agent_mcp_executor --> agent_tool_router
    agent_memory --> agent_memory_base
    agent_memory --> agent_memory_router
    agent_memory --> agent_memory_adapters
    agent_memory --> agent_memory_identity
    agent_memory --> agent_memory_taxonomy
    agent_memory --> agent_memory_tenancy
    agent_memory --> agent_memory_layered_store
    agent_memory --> agent_memory_forgetting
    agent_memory_adapters --> agent_memory_adapters_holographic_adapter
    agent_memory_adapters --> agent_memory_adapters_mem0_adapter
    agent_memory_adapters_holographic_adapter --> agent_memory_base
    agent_memory_adapters_holographic_adapter -.-> agent_logging_utils
    agent_memory_adapters_holographic_adapter -.-> agent_error_handler
    agent_memory_adapters_holographic_adapter --> agent_memory_markdown_syncer
    agent_memory_adapters_holographic_adapter --> agent_memory_file_watcher
    agent_memory_adapters_holographic_adapter -.-> agent_caching_multi_level_cache
    agent_memory_adapters_holographic_adapter --> agent_memory_observability
    agent_memory_adapters_mem0_adapter --> agent_memory_base
    agent_memory_adapters_mem0_adapter -.-> agent_logging_utils
    agent_memory_base -.-> agent_logging_utils
    agent_memory_broker --> agent_memory_layered_store
    agent_memory_broker --> agent_memory_tenancy
    agent_memory_context_assembler -.-> agent_logging_utils
    agent_memory_context_assembler --> agent_memory_observability
    agent_memory_file_watcher -.-> agent_logging_utils
    agent_memory_file_watcher --> agent_memory_markdown_syncer
    agent_memory_file_watcher --> agent_memory_observability
    agent_memory_filter -.-> agent_logging_utils
    agent_memory_filter -.-> agent_utils_sensitive_data_filter
    agent_memory_filter -.-> agent_utils_sensitive_data_filter
    agent_memory_forgetting -.-> agent_logging_utils
    agent_memory_forgetting --> agent_memory_identity
    agent_memory_forgetting --> agent_memory_taxonomy
    agent_memory_forgetting --> agent_memory_tenancy
    agent_memory_forgetting -.-> agent_observability_trace_v2
    agent_memory_forgetting -.-> agent_audit
    agent_memory_forgetting -.-> agent_observability_trace_v2
    agent_memory_forgetting -.-> agent_descriptors_registry
    agent_memory_forgetting -.-> agent_audit
    agent_memory_hotness_scorer -.-> agent_logging_utils
    agent_memory_hotness_scorer --> agent_memory_observability
    agent_memory_identity -.-> agent_logging_utils
    agent_memory_identity -.-> agent_audit
    agent_memory_layered_store -.-> agent_logging_utils
    agent_memory_layered_store --> agent_memory_identity
    agent_memory_layered_store --> agent_memory_long_term_memory
    agent_memory_layered_store --> agent_memory_taxonomy
    agent_memory_layered_store --> agent_memory_tenancy
    agent_memory_layered_store -.-> agent_utils_sensitive_data_filter
    agent_memory_layered_store -.-> agent_observability_trace_v2
    agent_memory_long_term_memory --> agent_memory_base
    agent_memory_long_term_memory -.-> agent_logging_utils
    agent_memory_long_term_memory -.-> agent_monitoring_business_metrics
    agent_memory_ltm_archive --> agent_memory_long_term_memory
    agent_memory_markdown_syncer -.-> agent_logging_utils
    agent_memory_observability -.-> agent_logging_utils
    agent_memory_observability -.-> agent_monitoring_business_metrics
    agent_memory_reviewer --> agent_memory_long_term_memory
    agent_memory_router --> agent_memory_base
    agent_memory_router --> agent_memory_adapters_holographic_adapter
    agent_memory_router --> agent_memory_adapters_mem0_adapter
    agent_memory_router -.-> agent_logging_utils
    agent_memory_router --> agent_memory_filter
    agent_memory_scoped_store --> agent_memory_broker
    agent_memory_scoped_store --> agent_memory_taxonomy
    agent_memory_scoped_store --> agent_memory_tenancy
    agent_memory_scoped_store --> agent_memory_quota
    agent_memory_scoped_store --> agent_memory_quota
    agent_memory_scoped_store -.-> agent_subagent_credentials
    agent_memory_scoped_store --> agent_memory_quota
    agent_memory_scoped_store --> agent_memory_layered_store
    agent_memory_scoped_store --> agent_memory_adapters_mem0_adapter
    agent_memory_short_term_memory --> agent_memory_base
    agent_memory_short_term_memory -.-> agent_logging_utils
    agent_memory_taxonomy -.-> agent_logging_utils
    agent_memory_taxonomy -.-> agent_observability_trace_v2
    agent_memory_tenancy -.-> agent_logging_utils
    agent_memory_tenancy --> agent_memory_taxonomy
    agent_memory_tenancy -.-> agent_observability_trace_v2
    agent_memory_tenancy -.-> agent_observability_trace_v2
    agent_memory_tenancy -.-> agent_observability_trace_v2
    agent_memory_topic_policy -.-> agent_topics
    agent_memory_topic_policy -.-> agent_subagent_memory_broker
    agent_memory_topic_policy -.-> agent_lines_registry
    agent_memory_topic_policy -.-> agent_audit_facade
    agent_memory_import_migrate -.-> agent_audit_facade
    agent_memory_import_redact -.-> agent_subagent_credentials
    agent_memory_import_service -.-> agent_audit_facade
    agent_memory_import_service -.-> agent_audit_facade
    agent_memory_import_service -.-> agent_knowledge_card
    agent_memory_import_service -.-> agent_audit_facade
    agent_memory_import_summarize -.-> agent_env_config_manager
    agent_memory_import_targets -.-> agent_topics
    agent_memory_import_targets -.-> agent_knowledge_card
    agent_memory_import_targets -.-> agent_knowledge_schema
    agent_memory_import_targets -.-> agent_knowledge_card
    agent_memory_import_transcript -.-> agent_audit_facade
    agent_memory_optimized --> agent_logging_utils
    agent_memory_optimized -.-> agent_utils
    agent_model_router_adapters -.-> agent_logging_utils
    agent_model_router_cost_tracker -.-> agent_observability_events
    agent_model_router_cost_tracker -.-> agent_audit_facade
    agent_model_router_observability -.-> agent_logging_utils
    agent_model_router_observability -.-> agent_monitoring_business_metrics
    agent_model_router_router -.-> agent_logging_utils
    agent_modules_api --> agent_api_envelope
    agent_modules_api --> agent_modules_registry
    agent_modules_api --> agent_server_auth
    agent_modules_api -.-> agent_server_routes__errors
    agent_modules_api --> agent_rate_limiter
    agent_modules_api -.-> agent_health_dashboard
    agent_modules_api --> agent_system_tools
    agent_modules_registry --> agent
    agent_monitoring --> agent_monitoring_config_observability
    agent_monitoring_alarm_metrics --> agent_monitoring_business_metrics
    agent_monitoring_alert_evaluator -.-> agent_logging_utils
    agent_monitoring_alert_evaluator --> agent_monitoring_tracing
    agent_monitoring_alert_evaluator --> agent_monitoring_metrics
    agent_monitoring_alert_evaluator -.-> agent_utils_singleton_manager
    agent_monitoring_alert_evaluator -.-> agent_utils_singleton_manager
    agent_monitoring_alert_evaluator -.-> agent_health_health_score
    agent_monitoring_alert_evaluator -.-> agent_health_health_score
    agent_monitoring_alert_manager --> agent_monitoring_tracing
    agent_monitoring_alert_manager -.-> agent_logging_utils
    agent_monitoring_alert_manager --> agent_monitoring_alert_evaluator
    agent_monitoring_alert_manager --> agent_monitoring_alert_notifier
    agent_monitoring_alert_manager --> agent_monitoring_self_healer
    agent_monitoring_alert_manager -.-> agent_human_in_the_loop_takeover_queue
    agent_monitoring_alert_manager -.-> agent_utils_singleton_manager
    agent_monitoring_alert_manager -.-> agent_human_in_the_loop_takeover_queue
    agent_monitoring_alert_manager -.-> agent_self_healing_policy
    agent_monitoring_alert_manager --> agent_monitoring_observability_config
    agent_monitoring_alert_manager -.-> agent_extensions_channel_bridge
    agent_monitoring_alert_notifier --> agent_monitoring_tracing
    agent_monitoring_alert_notifier -.-> agent_logging_utils
    agent_monitoring_alert_notifier -.-> agent_utils_singleton_manager
    agent_monitoring_alert_notifier --> agent_monitoring_observability_config
    agent_monitoring_alert_notifier --> agent_monitoring_prometheus
    agent_monitoring_business_metrics --> agent_monitoring_utils
    agent_monitoring_business_metrics -.-> agent_logging_utils
    agent_monitoring_business_metrics -.-> agent_circuit_breaker
    agent_monitoring_business_metrics -.-> agent_circuit_breaker
    agent_monitoring_chaos_injector --> agent_monitoring_tracing
    agent_monitoring_chaos_injector -.-> agent_logging_utils
    agent_monitoring_chaos_injector -.-> agent_utils_singleton_manager
    agent_monitoring_chaos_injector --> agent_monitoring_observability_config
    agent_monitoring_ci_status -.-> agent_utils
    agent_monitoring_ci_status -.-> agent_task_scheduler
    agent_monitoring_ci_status -.-> agent_task_scheduler
    agent_monitoring_config_observability --> agent_monitoring_observability_config
    agent_monitoring_config_observability --> agent_monitoring_tracing
    agent_monitoring_config_observability --> agent_monitoring_prometheus
    agent_monitoring_config_observability --> agent_monitoring_loki
    agent_monitoring_config_observability --> agent_monitoring_alert_notifier
    agent_monitoring_cost_brake -.-> agent_observability
    agent_monitoring_cost_brake -.-> agent_observability_events
    agent_monitoring_cost_brake -.-> agent_utils_atomic_write
    agent_monitoring_cost_brake -.-> agent_audit_facade
    agent_monitoring_cost_brake -.-> agent_utils_atomic_write
    agent_monitoring_coverage_gaps --> agent
    agent_monitoring_coverage_gaps --> agent
    agent_monitoring_coverage_gaps -.-> agent_utils_singleton_manager
    agent_monitoring_coverage_gaps -.-> agent_alarms
    agent_monitoring_coverage_gaps -.-> agent_alarms_collector
    agent_monitoring_coverage_gaps -.-> agent_alarms
    agent_monitoring_coverage_gaps -.-> agent_task_scheduler
    agent_monitoring_coverage_gaps -.-> agent_task_scheduler
    agent_monitoring_declared_units --> agent
    agent_monitoring_declared_units --> agent_monitoring_unit_monitor
    agent_monitoring_decorators --> agent_monitoring_metrics
    agent_monitoring_decorators --> agent_monitoring_tracing
    agent_monitoring_decorators --> agent_monitoring_error_reporter
    agent_monitoring_decorators -.-> agent_error_handler
    agent_monitoring_decorators -.-> agent_error_handler
    agent_monitoring_dependency_probe -.-> agent_extensions_channels_installer
    agent_monitoring_dependency_probe -.-> agent_extensions_store
    agent_monitoring_dependency_probe -.-> agent_extensions_channel_env_bridge
    agent_monitoring_error_reporter -.-> agent_logging_utils
    agent_monitoring_error_reporter --> agent_monitoring_tracing
    agent_monitoring_error_reporter -.-> agent_error_handler
    agent_monitoring_error_reporter -.-> agent_utils_singleton_manager
    agent_monitoring_error_reporter -.-> agent_error_reporting_config
    agent_monitoring_insights --> agent_monitoring_cost_brake
    agent_monitoring_insights -.-> agent_observability
    agent_monitoring_insights -.-> agent_capregistry_pruning
    agent_monitoring_log_anomaly -.-> agent_task_scheduler
    agent_monitoring_log_anomaly -.-> agent_task_scheduler
    agent_monitoring_loki -.-> agent_logging_utils
    agent_monitoring_loki -.-> agent_utils_singleton_manager
    agent_monitoring_loki --> agent_monitoring_observability_config
    agent_monitoring_metrics -.-> agent_logging_utils
    agent_monitoring_observability_config --> agent_monitoring_tracing
    agent_monitoring_observability_config -.-> agent_logging_utils
    agent_monitoring_observability_config -.-> agent_utils_singleton_manager
    agent_monitoring_observability_config -.-> agent_disaster_recovery
    agent_monitoring_observability_optimizations --> agent_monitoring_tracing
    agent_monitoring_observability_optimizations -.-> agent_utils_singleton_manager
    agent_monitoring_optimized_metrics --> agent_monitoring_tracing
    agent_monitoring_optimized_metrics -.-> agent_utils_singleton_manager
    agent_monitoring_performance -.-> agent_logging_utils
    agent_monitoring_performance --> agent_monitoring_tracing
    agent_monitoring_performance -.-> agent_utils_singleton_manager
    agent_monitoring_performance_optimization --> agent_monitoring_tracing
    agent_monitoring_performance_optimization -.-> agent_utils_singleton_manager
    agent_monitoring_performance_optimization --> agent_monitoring_tracing
    agent_monitoring_prometheus -.-> agent_logging_utils
    agent_monitoring_prometheus -.-> agent_error_handler
    agent_monitoring_prometheus -.-> agent_error_handler
    agent_monitoring_prometheus --> agent_monitoring_observability_config
    agent_monitoring_prometheus -.-> agent_error_handler
    agent_monitoring_prometheus -.-> agent_error_handler
    agent_monitoring_prometheus -.-> agent_llm_response_cache
    agent_monitoring_prometheus -.-> agent_error_handler
    agent_monitoring_prometheus -.-> agent_error_handler
    agent_monitoring_prometheus --> agent_monitoring_observability_config
    agent_monitoring_replay_storage -.-> agent_utils_singleton_manager
    agent_monitoring_replay_storage --> agent_monitoring_observability_config
    agent_monitoring_resource_monitor --> agent_monitoring_tracing
    agent_monitoring_resource_monitor -.-> agent_logging_utils
    agent_monitoring_resource_monitor -.-> agent_utils_singleton_manager
    agent_monitoring_resource_monitor --> agent_monitoring_observability_config
    agent_monitoring_resource_monitor --> agent_monitoring_business_metrics
    agent_monitoring_search -.-> agent_logging_utils
    agent_monitoring_search --> agent_monitoring_tracing
    agent_monitoring_search -.-> agent_common_stop_mixin
    agent_monitoring_search -.-> agent_utils_singleton_manager
    agent_monitoring_search --> agent_monitoring_observability_config
    agent_monitoring_self_healer --> agent_monitoring_tracing
    agent_monitoring_self_healer -.-> agent_logging_utils
    agent_monitoring_self_healer -.-> agent_utils
    agent_monitoring_self_healer -.-> agent_utils_singleton_manager
    agent_monitoring_self_healer -.-> agent_circuit_breaker
    agent_monitoring_self_healer --> agent_monitoring_observability_config
    agent_monitoring_self_healer -.-> agent_permission_system
    agent_monitoring_self_healer -.-> agent_circuit_breaker
    agent_monitoring_self_healer -.-> agent_health_assessor
    agent_monitoring_self_healer -.-> agent_self_healing_policy
    agent_monitoring_sensitive_data_filter -.-> agent_utils_sensitive_data_filter
    agent_monitoring_sensitive_data_filter -.-> agent_utils_singleton_manager
    agent_monitoring_slo_report_scheduler -.-> agent_utils
    agent_monitoring_trace_http_client -.-> agent_logging_utils
    agent_monitoring_trace_http_client --> agent_monitoring_tracing
    agent_monitoring_tracing -.-> agent_logging_utils
    agent_monitoring_tracing -.-> agent_observability_subscriber
    agent_monitoring_tracing -.-> agent_observability_subscriber
    agent_monitoring_tracing -.-> agent_utils_singleton_manager
    agent_monitoring_tracing_cache --> agent_monitoring_tracing
    agent_monitoring_tracing_cache -.-> agent_utils_singleton_manager
    agent_monitoring_tracing_cache --> agent_monitoring_observability_config
    agent_monitoring_tracing_config --> agent_monitoring_observability_config
    agent_monitoring_tracing_perf -.-> agent_logging_utils
    agent_monitoring_tracing_sampling -.-> agent_utils_singleton_manager
    agent_monitoring_unit_probes -.-> agent_skills_mgmt
    agent_monitoring_unit_probes -.-> agent_skills_mgmt_file_store
    agent_monitoring_unit_probes -.-> agent_skills_mgmt
    agent_monitoring_unit_probes -.-> agent_task_scheduler
    agent_monitoring_unit_probes -.-> agent_utils_singleton_manager
    agent_multi_tenant -.-> agent_monitoring_tracing
    agent_network -.-> agent_network_config
    agent_network --> agent_network_config_validator
    agent_network_observability -.-> agent_logging_utils
    agent_network_observability -.-> agent_monitoring_business_metrics
    agent_network_config --> agent_logging_utils
    agent_network_config --> agent_env_config_manager
    agent_network_config --> agent_llm_default
    agent_network_config -.-> agent_tools
    agent_network_config -.-> agent_guardrails_ssrf_guard
    agent_observability_acr --> agent_observability
    agent_observability_acr --> agent_observability_events
    agent_observability_arch_rules --> agent_observability_dependency_graph
    agent_observability_cost_calibration --> agent_observability
    agent_observability_escape --> agent_observability
    agent_observability_escape --> agent_observability_acr
    agent_observability_escape --> agent_observability_events
    agent_observability_events -.-> agent_utils_cross_process_lock
    agent_observability_events -.-> agent_utils_obs_hooks
    agent_observability_events -.-> agent_safe_paths
    agent_observability_events --> agent_observability_trace_v2
    agent_observability_events --> agent_observability_trace_v2
    agent_observability_events -.-> agent_skills_mgmt_log_archiver
    agent_observability_events -.-> agent_audit
    agent_observability_model_degrade --> agent_observability
    agent_observability_model_degrade --> agent_observability_events
    agent_observability_subscriber -.-> agent_logging_utils
    agent_observability_tool_trace -.-> agent_logging_utils
    agent_observability_trace_v2 -.-> agent_utils_cross_process_lock
    agent_observability_trace_v2 -.-> agent_utils_obs_hooks
    agent_observability_trace_v2 -.-> agent_descriptors_bridge
    agent_observability_trace_v2 -.-> agent_descriptors_registry
    agent_observability_trace_v2 -.-> agent_utils_sensitive_data_filter
    agent_observability_trace_v2 -.-> agent_audit_facade
    agent_observability_trace_v2 -.-> agent_audit_facade
    agent_observability_trace_v2 -.-> agent_audit_facade
    agent_observability_trace_v2 -.-> agent_audit_facade
    agent_observability_trace_v2 --> agent
    agent_observability_trace_v2 -.-> agent_utils_atomic_write
    agent_observability_trace_v2 -.-> agent_descriptors_registry
    agent_observability_tracer -.-> agent_monitoring_tracing
    agent_observability_utc --> agent
    agent_observability_utc --> agent_observability
    agent_observability_utc --> agent_observability_acr
    agent_observability_utc --> agent_observability_events
    agent_observability_utc --> agent_observability
    agent_observability_utc -.-> agent_model_router_cost_tracker
    agent_observability_utc -.-> agent_model_router_cost_tracker
    agent_observability_utc -.-> agent_eval_baseline
    agent_observability_utc -.-> agent_utils_atomic_write
    agent_orchestration --> agent_orchestration_runtime
    agent_orchestration --> agent_orchestration_whitelist
    agent_orchestration_runs --> agent_orchestration_paths
    agent_orchestration_runtime --> agent_orchestration_paths
    agent_orchestration_runtime -.-> agent_utils
    agent_orchestration_runtime -.-> agent_sandbox
    agent_orchestration_runtime --> agent_orchestration_whitelist
    agent_orchestration_runtime -.-> agent_utils
    agent_orchestration_runtime -.-> agent_audit_facade
    agent_orchestration_runtime --> agent_orchestration_state
    agent_orchestration_runtime --> agent
    agent_orchestration_runtime --> agent
    agent_orchestration_runtime --> agent_orchestration_runs
    agent_orchestration_runtime -.-> agent_proc_tree
    agent_orchestration_runtime --> agent_orchestration_state
    agent_orchestration_state -.-> agent_sandbox
    agent_orchestration_whitelist -.-> agent_lines
    agent_orchestration_whitelist -.-> agent_subagent_assembly
    agent_orchestration_whitelist -.-> agent_lines
    agent_orchestration_whitelist -.-> agent_lines
    agent_orchestration_whitelist --> agent
    agent_orchestration_whitelist --> agent
    agent_orchestration_whitelist -.-> agent_lines
    agent_orchestration_whitelist -.-> agent_subagent_assembly
    agent_orchestrator_lifecycle_manager -.-> agent_logging_utils
    agent_orchestrator_lifecycle_manager --> agent_orchestrator_turn_state
    agent_orchestrator_lifecycle_manager -.-> agent_monitoring_tracing
    agent_orchestrator_lifecycle_manager -.-> agent_digital_life
    agent_orchestrator_lifecycle_manager -.-> agent_sensor_config
    agent_orchestrator_lifecycle_manager -.-> agent_lines_context_window
    agent_orchestrator_lifecycle_manager -.-> agent_tools_core_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_file_tools_reg
    agent_orchestrator_lifecycle_manager -.-> agent_tools_web_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_ext_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_pdf_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_software_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_system_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_code_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_search_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_subagent_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_fan_out_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_plan_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_plan_mode_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_goal_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_ask_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_session_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_subagent_control
    agent_orchestrator_lifecycle_manager -.-> agent_tools_extra_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_git_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_worktree_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_translate_research_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_test_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_notify_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_db_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_lint_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_ui_guard_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_terminal_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_docx_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_xlsx_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_pptx_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_office_write_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_image_read_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_orchestration_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_mcp_resource_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_skill_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_skill_node_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_collab_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_workspace_env_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_team_task_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_schedule_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_session_message_tools
    agent_orchestrator_lifecycle_manager -.-> agent_tools_core_tools
    agent_orchestrator_lifecycle_manager -.-> agent_utils_compatibility
    agent_orchestrator_lifecycle_manager -.-> agent_system_prompt_config
    agent_orchestrator_lifecycle_manager -.-> agent_learning_novelty_hooks
    agent_orchestrator_lifecycle_manager -.-> agent_memory_router
    agent_orchestrator_lifecycle_manager -.-> agent_workflow_engine_engine
    agent_orchestrator_lifecycle_manager -.-> agent_workflow_engine_builtin_rules
    agent_orchestrator_lifecycle_manager -.-> agent_state_manager
    agent_orchestrator_lifecycle_manager -.-> agent_extensions_manager
    agent_orchestrator_lifecycle_manager -.-> agent_network_config
    agent_orchestrator_lifecycle_manager --> agent
    agent_orchestrator_lifecycle_manager --> agent
    agent_orchestrator_lifecycle_manager -.-> agent_tools_discovery_service
    agent_orchestrator_lifecycle_manager -.-> agent_extensions_market
    agent_orchestrator_lifecycle_manager --> agent
    agent_orchestrator_lifecycle_manager -.-> agent_process_distill_tools
    agent_orchestrator_lifecycle_manager -.-> agent_knowledge_tools
    agent_orchestrator_lifecycle_manager --> agent
    agent_orchestrator_lifecycle_manager -.-> agent_memory_short_term_memory
    agent_orchestrator_lifecycle_manager -.-> agent_memory_long_term_memory
    agent_orchestrator_lifecycle_manager -.-> agent_memory_reviewer
    agent_orchestrator_lifecycle_manager -.-> agent_tool_calling
    agent_orchestrator_lifecycle_manager -.-> agent_subagent_lifecycle
    agent_orchestrator_lifecycle_manager -.-> agent_extensions_manager
    agent_orchestrator_lifecycle_manager --> agent
    agent_orchestrator_lifecycle_manager -.-> agent_subagent
    agent_orchestrator_lifecycle_manager -.-> agent_tool_calling
    agent_orchestrator_lifecycle_manager -.-> agent_web
    agent_orchestrator_message_handler -.-> agent_logging_utils
    agent_orchestrator_message_handler --> agent_orchestrator_dialog_state
    agent_orchestrator_observability -.-> agent_logging_utils
    agent_orchestrator_observability -.-> agent_monitoring_business_metrics
    agent_orchestrator_orchestrator --> agent
    agent_orchestrator_orchestrator -.-> agent_autonomy
    agent_orchestrator_orchestrator -.-> agent_guardrails_input_guard
    agent_orchestrator_orchestrator -.-> agent_guardrails_output_guard
    agent_orchestrator_orchestrator -.-> agent_observability_subscriber
    agent_orchestrator_orchestrator --> agent_orchestrator_message_handler
    agent_orchestrator_orchestrator --> agent_orchestrator_response_builder
    agent_orchestrator_orchestrator -.-> agent_logging_utils
    agent_orchestrator_orchestrator --> agent_orchestrator_routing_observability
    agent_orchestrator_orchestrator -.-> agent_tool_calling
    agent_orchestrator_orchestrator -.-> agent_tool_router
    agent_orchestrator_orchestrator -.-> agent_tool_router_hybrid
    agent_orchestrator_orchestrator --> agent_orchestrator_prompt_builder
    agent_orchestrator_orchestrator -.-> agent_system_prompt_manager
    agent_orchestrator_orchestrator --> agent_orchestrator_turn_state
    agent_orchestrator_orchestrator -.-> agent_digital_life
    agent_orchestrator_orchestrator -.-> agent_system_prompt_config
    agent_orchestrator_orchestrator -.-> agent_system_prompt_config
    agent_orchestrator_orchestrator -.-> agent_tools_plan_tools
    agent_orchestrator_orchestrator -.-> agent_observability_trace_v2
    agent_orchestrator_orchestrator -.-> agent_observability_trace_v2
    agent_orchestrator_orchestrator -.-> agent_observability
    agent_orchestrator_orchestrator -.-> agent_learning_metrics
    agent_orchestrator_orchestrator -.-> agent_monitoring_prometheus
    agent_orchestrator_orchestrator -.-> agent_chat_limits
    agent_orchestrator_orchestrator -.-> agent_verification_output_validator
    agent_orchestrator_orchestrator -.-> agent_lines
    agent_orchestrator_orchestrator --> agent_orchestrator_dialog_state
    agent_orchestrator_orchestrator -.-> agent_response_workflows
    agent_orchestrator_orchestrator --> agent_orchestrator_dialog_state
    agent_orchestrator_orchestrator -.-> agent_state_manager
    agent_orchestrator_orchestrator -.-> agent_state_manager
    agent_orchestrator_orchestrator -.-> agent_workflow_learning_models
    agent_orchestrator_orchestrator -.-> agent_state_manager
    agent_orchestrator_orchestrator -.-> agent_prompt_tiers
    agent_orchestrator_orchestrator -.-> agent_collab_context_block
    agent_orchestrator_orchestrator -.-> agent_guardrails_injection_defense
    agent_orchestrator_orchestrator -.-> agent_skills_mgmt_experience_index
    agent_orchestrator_orchestrator -.-> agent_memory_topic_policy
    agent_orchestrator_orchestrator -.-> agent_monitoring_prometheus
    agent_orchestrator_orchestrator -.-> agent_context_assembler
    agent_orchestrator_orchestrator -.-> agent_prompt_tiers
    agent_orchestrator_orchestrator -.-> agent_context_plan_mode
    agent_orchestrator_orchestrator -.-> agent_context_goal
    agent_orchestrator_orchestrator -.-> agent_context_work_mode
    agent_orchestrator_orchestrator -.-> agent_collab_context_block
    agent_orchestrator_orchestrator -.-> agent_system_prompt_manager
    agent_orchestrator_orchestrator -.-> agent_state_manager
    agent_orchestrator_orchestrator -.-> agent_cognitive_reflection
    agent_orchestrator_orchestrator -.-> agent_memory_topic_policy
    agent_orchestrator_orchestrator -.-> agent_autonomy
    agent_orchestrator_orchestrator -.-> agent_autonomy
    agent_orchestrator_orchestrator -.-> agent_session_manager
    agent_orchestrator_orchestrator -.-> agent_lines
    agent_orchestrator_orchestrator -.-> agent_state_manager
    agent_orchestrator_orchestrator --> agent_orchestrator_dialog_state
    agent_orchestrator_orchestrator -.-> agent_memory_topic_policy
    agent_orchestrator_orchestrator -.-> agent_monitoring_prometheus
    agent_orchestrator_orchestrator --> agent
    agent_orchestrator_orchestrator -.-> agent_prompt_tiers
    agent_orchestrator_orchestrator -.-> agent_skills_mgmt_loader
    agent_orchestrator_orchestrator -.-> agent_lines
    agent_orchestrator_orchestrator --> agent
    agent_orchestrator_orchestrator -.-> agent_prompt_tiers
    agent_orchestrator_orchestrator -.-> agent_capregistry_invoke
    agent_orchestrator_orchestrator -.-> agent_inbound_readonly
    agent_orchestrator_orchestrator -.-> agent_lines
    agent_orchestrator_orchestrator -.-> agent_tool_schema_pruner
    agent_orchestrator_orchestrator -.-> agent_tool_fewshot_store
    agent_orchestrator_orchestrator --> agent_orchestrator_prompt_builder
    agent_orchestrator_orchestrator -.-> agent_inbound_readonly
    agent_orchestrator_orchestrator -.-> agent_lines
    agent_orchestrator_orchestrator -.-> agent_monitoring_llm_monitor
    agent_orchestrator_orchestrator -.-> agent_tools_prompt_guard
    agent_orchestrator_orchestrator -.-> agent_system_prompt_manager
    agent_orchestrator_orchestrator -.-> agent_capregistry_pruning
    agent_orchestrator_orchestrator --> agent
    agent_orchestrator_orchestrator -.-> agent_capregistry_pruning
    agent_orchestrator_orchestrator --> agent
    agent_orchestrator_prompt_builder -.-> agent_logging_utils
    agent_orchestrator_prompt_builder -.-> agent_prompt_manager_roles
    agent_orchestrator_prompt_builder -.-> agent_system_prompt_manager
    agent_orchestrator_prompt_builder -.-> agent_lines
    agent_orchestrator_prompt_builder -.-> agent_digital_life
    agent_orchestrator_response_builder -.-> agent_logging_utils
    agent_orchestrator_routing_observability -.-> agent_logging_utils
    agent_orchestrator_routing_observability -.-> agent_monitoring_prometheus
    agent_orchestrator_status_reporter --> agent
    agent_orchestrator_subagent_manager -.-> agent_subagent_container
    agent_orchestrator_subagent_manager -.-> agent_subagent_container
    agent_orchestrator_subagent_manager -.-> agent_subagent
    agent_orchestrator_subagent_manager -.-> agent_subagent
    agent_orchestrator_task_dispatcher -.-> agent_system_prompt_config
    agent_orchestrator_task_dispatcher -.-> agent_system_prompt_config
    agent_p6 --> agent_p6_snapshot
    agent_p6 --> agent_p6_performance
    agent_p6 --> agent_p6_frequency
    agent_p6_frequency -.-> agent_logging_utils
    agent_p6_observability -.-> agent_logging_utils
    agent_p6_observability -.-> agent_monitoring_business_metrics
    agent_p6_performance -.-> agent_logging_utils
    agent_p6_snapshot --> agent_p6_performance
    agent_p6_snapshot --> agent_p6_frequency
    agent_p6_snapshot -.-> agent_logging_utils
    agent_p6_snapshot -.-> agent_behavior_controller
    agent_p6_config_loader --> agent_p6_snapshot
    agent_p6_snapshot --> agent_logging_utils
    agent_p6_snapshot --> agent_behavior_controller
    agent_performance_logging --> agent_logging_utils
    agent_performance_logging -.-> agent_monitoring_performance
    agent_performance_monitor --> agent_logging_utils
    agent_performance_monitor -.-> agent_monitoring_performance
    agent_permission_system -.-> agent_policy
    agent_permission_system -.-> agent_policy
    agent_policy --> agent_policy_decisions
    agent_policy --> agent_policy_egress
    agent_policy --> agent_policy_engine
    agent_policy --> agent_policy_inbox
    agent_policy --> agent_policy_matcher
    agent_policy --> agent_policy_models
    agent_policy --> agent_policy_signing
    agent_policy --> agent_policy_simulator
    agent_policy --> agent_policy_store
    agent_policy --> agent_policy_taint
    agent_policy_decisions --> agent_policy_models
    agent_policy_decisions -.-> agent_utils_cross_process_lock
    agent_policy_decisions -.-> agent_observability_events
    agent_policy_egress --> agent_policy_engine
    agent_policy_egress --> agent_policy_models
    agent_policy_egress --> agent_policy_taint
    agent_policy_egress -.-> agent_observability_events
    agent_policy_engine --> agent_policy_decisions
    agent_policy_engine --> agent_policy_matcher
    agent_policy_engine --> agent_policy_models
    agent_policy_engine --> agent_policy_store
    agent_policy_engine -.-> agent_audit_facade
    agent_policy_engine -.-> agent_observability
    agent_policy_engine -.-> agent_observability_events
    agent_policy_engine -.-> agent_audit_facade
    agent_policy_engine --> agent_policy_inbox
    agent_policy_inbox --> agent_policy_models
    agent_policy_matcher --> agent_policy_models
    agent_policy_signing --> agent_policy_models
    agent_policy_simulator --> agent_policy_decisions
    agent_policy_simulator --> agent_policy_engine
    agent_policy_simulator --> agent_policy_models
    agent_policy_simulator --> agent_policy_store
    agent_policy_simulator --> agent_policy_engine
    agent_policy_store --> agent_policy_matcher
    agent_policy_store --> agent_policy_models
    agent_policy_store --> agent_policy_signing
    agent_policy_store --> agent_policy_matcher
    agent_policy_taint --> agent_policy_models
    agent_policy_taint -.-> agent_utils_sensitive_data_filter
    agent_policy_taint -.-> agent_observability_events
    agent_policy_taint -.-> agent_audit_facade
    agent_preflight --> agent_preflight_runner
    agent_preflight___main__ --> agent_preflight_runner
    agent_preflight_runner --> agent
    agent_process_distill_distiller --> agent_process_distill_models
    agent_process_distill_distiller --> agent_process_distill_prompts
    agent_process_distill_merge --> agent_process_distill_models
    agent_process_distill_service --> agent_process_distill
    agent_process_distill_service --> agent_process_distill_distiller
    agent_process_distill_service --> agent_process_distill_merge
    agent_process_distill_service --> agent_process_distill_models
    agent_process_distill_service --> agent_process_distill_solidify
    agent_process_distill_service -.-> agent_env_config_manager
    agent_process_distill_service -.-> agent_state_manager
    agent_process_distill_service -.-> agent_state_manager
    agent_process_distill_solidify --> agent_process_distill_models
    agent_process_distill_solidify -.-> agent_workflow_learning_models
    agent_process_distill_solidify --> agent
    agent_process_distill_solidify -.-> agent_workflow_learning_generator
    agent_process_distill_solidify -.-> agent_workflow_learning_matcher
    agent_process_distill_solidify -.-> agent_workflow_learning_repository
    agent_process_distill_solidify -.-> agent_skills_mgmt
    agent_process_distill_sources -.-> agent_knowledge_search
    agent_process_distill_sources --> agent_process_distill_models
    agent_process_distill_sources --> agent_process_distill_prompts
    agent_process_distill_sources -.-> agent_knowledge_card
    agent_process_distill_tools --> agent_process_distill_service
    agent_process_distill_tools --> agent
    agent_process_distill_tools --> agent
    agent_process_distill_tools -.-> agent_async_executor
    agent_prometheus_exporter -.-> agent_monitoring_prometheus
    agent_prompt_conflict --> agent_system_prompt_config
    agent_prompt_conflict --> agent_system_prompt_config
    agent_prompt_manager_deployment -.-> agent_logging_utils
    agent_prompt_manager_deployment -.-> agent_utils_singleton_manager
    agent_prompt_manager_deployment --> agent_prompt_manager_version_control
    agent_prompt_manager_deployment --> agent_prompt_manager_version_control
    agent_prompt_manager_observability -.-> agent_logging_utils
    agent_prompt_manager_observability -.-> agent_monitoring_business_metrics
    agent_prompt_manager_registry -.-> agent_logging_utils
    agent_prompt_manager_registry -.-> agent_utils_singleton_manager
    agent_prompt_manager_storage -.-> agent_logging_utils
    agent_prompt_manager_storage -.-> agent_utils_singleton_manager
    agent_prompt_manager_version_control -.-> agent_logging_utils
    agent_prompt_manager_version_control -.-> agent_utils_singleton_manager
    agent_prompt_tiers --> agent_system_prompt_manager
    agent_pty_session -.-> agent_utils
    agent_pty_session -.-> agent_audit_facade
    agent_pty_session -.-> agent_sandbox
    agent_pty_session --> agent_proc_tree
    agent_quality_observability -.-> agent_logging_utils
    agent_quality_observability -.-> agent_monitoring_business_metrics
    agent_rate_limiter --> agent_logging_utils
    agent_rate_limiter -.-> agent_monitoring_metrics
    agent_rate_limiter -.-> agent_lines
    agent_repair --> agent_repair_budget
    agent_repair --> agent_repair_delegate
    agent_repair --> agent_repair_guardrails
    agent_repair --> agent_repair_models
    agent_repair --> agent_repair_policy
    agent_repair --> agent_repair_trace
    agent_repair_budget --> agent_repair_models
    agent_repair_budget --> agent_repair_policy
    agent_repair_delegate --> agent_repair_budget
    agent_repair_delegate --> agent_repair_guardrails
    agent_repair_delegate --> agent_repair_models
    agent_repair_delegate --> agent_repair_policy
    agent_repair_delegate --> agent_repair_trace
    agent_repair_delegate -.-> agent_subagent_delegation
    agent_repair_delegate -.-> agent_subagent_delegation
    agent_repair_delegate --> agent_repair_budget
    agent_repair_diagnose --> agent_repair
    agent_repair_diagnose --> agent_repair_models
    agent_repair_diagnose --> agent_repair_policy
    agent_repair_diagnose --> agent_repair_trace
    agent_repair_diagnose -.-> agent_utils
    agent_repair_diagnose -.-> agent_eval
    agent_repair_diagnose -.-> agent_eval
    agent_repair_diagnose -.-> agent_audit_facade
    agent_repair_gitio -.-> agent_utils
    agent_repair_guardrails --> agent_repair_models
    agent_repair_guardrails --> agent_repair_policy
    agent_repair_locate --> agent_repair
    agent_repair_locate --> agent_repair_diagnose
    agent_repair_locate --> agent_repair_models
    agent_repair_locate --> agent_repair_policy
    agent_repair_locate --> agent_repair_trace
    agent_repair_locate -.-> agent_descriptors_registry
    agent_repair_patchapply --> agent_repair_guardrails
    agent_repair_pipeline --> agent_repair
    agent_repair_pipeline --> agent_repair_budget
    agent_repair_pipeline --> agent_repair_models
    agent_repair_pipeline --> agent_repair_policy
    agent_repair_pipeline --> agent_repair_trace
    agent_repair_pipeline --> agent_repair_trace
    agent_repair_pipeline --> agent_repair
    agent_repair_pipeline --> agent_repair
    agent_repair_pipeline --> agent_repair
    agent_repair_pipeline --> agent_repair
    agent_repair_pipeline --> agent_repair_delegate
    agent_repair_propose --> agent_repair
    agent_repair_propose --> agent_repair_guardrails
    agent_repair_propose --> agent_repair_models
    agent_repair_propose --> agent_repair_policy
    agent_repair_propose --> agent_repair_trace
    agent_repair_trace --> agent_repair_models
    agent_repair_trace -.-> agent_observability_trace_v2
    agent_repair_trace -.-> agent_observability_trace_v2
    agent_repair_trace -.-> agent_observability_events
    agent_repair_trace -.-> agent_observability_trace_v2
    agent_repair_trace -.-> agent_audit_facade
    agent_repair_trace -.-> agent_observability_events
    agent_repair_verify --> agent_repair_diagnose
    agent_repair_verify --> agent_repair_models
    agent_repair_verify --> agent_repair_patchapply
    agent_repair_verify --> agent_repair_policy
    agent_repair_verify --> agent_repair_trace
    agent_response_workflows -.-> agent_lines_models
    agent_response_workflows --> agent_timeout_budget
    agent_response_workflows --> agent_timeout_budget
    agent_retention --> agent_retention_archiver
    agent_retention --> agent_retention_guard
    agent_retention --> agent_retention_manifest
    agent_retention --> agent_retention_metrics
    agent_retention --> agent_retention_policy
    agent_retention --> agent_retention_restorer
    agent_retention --> agent_retention_scan
    agent_retention --> agent_retention_scheduler
    agent_retention_archiver --> agent_retention_manifest
    agent_retention_archiver --> agent_retention_policy
    agent_retention_archiver --> agent_retention_scan
    agent_retention_archiver --> agent_retention_guard
    agent_retention_archiver --> agent_retention_guard
    agent_retention_archiver -.-> agent_skills_mgmt_log_archiver
    agent_retention_archiver -.-> agent_audit
    agent_retention_archiver -.-> agent_audit_facade
    agent_retention_archiver -.-> agent_observability_events
    agent_retention_guard --> agent_retention_policy
    agent_retention_guard --> agent_retention_scan
    agent_retention_manifest --> agent_retention_scan
    agent_retention_metrics --> agent_retention_policy
    agent_retention_metrics -.-> agent_observability_utc
    agent_retention_metrics -.-> agent_digestion_shadow
    agent_retention_metrics -.-> agent_audit_chain
    agent_retention_restorer --> agent_retention_manifest
    agent_retention_restorer --> agent_retention_policy
    agent_retention_restorer --> agent_retention_scan
    agent_retention_scan --> agent_retention_policy
    agent_retention_scheduler --> agent_retention_archiver
    agent_retention_scheduler --> agent_retention_policy
    agent_retention_scheduler -.-> agent_task_scheduler
    agent_runtime_capability -.-> agent_subagent
    agent_runtime_capability -.-> agent_subagent
    agent_safety_guard -.-> agent_utils_singleton_manager
    agent_sandbox --> agent_sandbox_fs_fence
    agent_sandbox --> agent_sandbox_preset
    agent_sandbox --> agent_sandbox_shell_run
    agent_sandbox --> agent_sandbox_win_acl
    agent_sandbox --> agent_sandbox_preset
    agent_sandbox --> agent_sandbox_win_acl
    agent_sandbox --> agent_sandbox_win_token
    agent_sandbox_fs_fence --> agent_sandbox_preset
    agent_sandbox_preset -.-> agent_audit_facade
    agent_sandbox_shell_run --> agent_sandbox_preset
    agent_sandbox_shell_run --> agent_sandbox_win_acl
    agent_sandbox_shell_run --> agent_sandbox_win_token
    agent_sandbox_shell_run --> agent_sandbox_win_acl
    agent_sandbox_shell_run -.-> agent_context_spill
    agent_sandbox_win_token --> agent_sandbox_win_acl
    agent_scheduling --> agent_logging_utils
    agent_scheduling -.-> agent_utils_singleton_manager
    agent_search_aggregator --> agent_logging_utils
    agent_search_performance_monitor --> agent_logging_utils
    agent_search_performance_monitor -.-> agent_monitoring_search
    agent_security --> agent_security_actor_matrix
    agent_security --> agent_security_alerts
    agent_security --> agent_security_approval_guard
    agent_security --> agent_security_approval_session
    agent_security --> agent_security_identity
    agent_security --> agent_security_pii
    agent_security_approval_guard --> agent_security_alerts
    agent_security_approval_guard --> agent_security_pii
    agent_security_approval_guard --> agent_security_actor_matrix
    agent_security_approval_guard --> agent_security_identity
    agent_security_approval_guard --> agent_security_identity
    agent_security_approval_guard -.-> agent_observability_events
    agent_security_approval_session --> agent_security_pii
    agent_security_governance_bridge -.-> agent_descriptors_registry
    agent_security_governance_bridge --> agent_security_approval_guard
    agent_security_identity --> agent_security_actor_matrix
    agent_security_pii -.-> agent_utils_sensitive_data_filter
    agent_security_service_account -.-> agent_tool_gate
    agent_security_service_account -.-> agent_tool_gate
    agent_security_service_account -.-> agent_tool_gate
    agent_security_tenant -.-> agent_observability_trace_v2
    agent_security_tenant -.-> agent_lines_models
    agent_security_utils --> agent_logging_utils
    agent_self_healing_levels -.-> agent_safe_paths
    agent_self_healing_levels -.-> agent_observability_events
    agent_self_healing_levels -.-> agent_audit_facade
    agent_self_healing_levels -.-> agent_monitoring_alert_evaluator
    agent_self_healing_levels -.-> agent_monitoring_alert_manager
    agent_self_healing_release_bundle --> agent_self_healing_levels
    agent_self_healing_saga --> agent_self_healing_levels
    agent_self_healing_watchdog_singleton -.-> agent_utils_cross_process_lock
    agent_server_auth -.-> agent_security_identity
    agent_server_auth -.-> agent_security_identity
    agent_server_auth -.-> agent_security_identity
    agent_server_auth --> agent_api_envelope
    agent_server_port_guard --> agent_logging_utils
    agent_server_routes_observability -.-> agent_logging_utils
    agent_server_routes_observability -.-> agent_monitoring_business_metrics
    agent_server_routes_routes_agent_lines -.-> agent_lines
    agent_server_routes_routes_agent_lines -.-> agent_server_auth
    agent_server_routes_routes_agent_lines --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_agent_lines --> agent_server_routes__errors
    agent_server_routes_routes_agent_lines -.-> agent_subagent_assembly
    agent_server_routes_routes_agent_lines -.-> agent_subagent_assembly
    agent_server_routes_routes_agent_lines -.-> agent_tools_subagent_tools
    agent_server_routes_routes_agent_lines -.-> agent_subagent_readonly_policy
    agent_server_routes_routes_agent_lines --> agent
    agent_server_routes_routes_agent_lines -.-> agent_lines_callability
    agent_server_routes_routes_agent_lines --> agent
    agent_server_routes_routes_agent_lines -.-> agent_tools_persistence
    agent_server_routes_routes_agent_lines --> agent
    agent_server_routes_routes_agent_lines -.-> agent_orchestrator_prompt_builder
    agent_server_routes_routes_agent_lines -.-> agent_prompt_manager_roles
    agent_server_routes_routes_agent_lines -.-> agent_lines_callability
    agent_server_routes_routes_agent_lines -.-> agent_lines_callability
    agent_server_routes_routes_agent_lines -.-> agent_memory_topic_policy
    agent_server_routes_routes_agent_lines -.-> agent_lines_context_window
    agent_server_routes_routes_agent_lines --> agent
    agent_server_routes_routes_approval -.-> agent_security
    agent_server_routes_routes_approval -.-> agent_security
    agent_server_routes_routes_approval -.-> agent_security_actor_matrix
    agent_server_routes_routes_approval -.-> agent_server_auth
    agent_server_routes_routes_approval -.-> agent_security_actor_matrix
    agent_server_routes_routes_approval -.-> agent_skills_mgmt_approval
    agent_server_routes_routes_approval -.-> agent_approval_surface
    agent_server_routes_routes_approval -.-> agent_security_governance_bridge
    agent_server_routes_routes_approval -.-> agent_security_governance_bridge
    agent_server_routes_routes_ask -.-> agent_server_auth
    agent_server_routes_routes_ask --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_ask --> agent_server_routes__errors
    agent_server_routes_routes_ask -.-> agent_context
    agent_server_routes_routes_assets -.-> agent_server_auth
    agent_server_routes_routes_assets --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_assets -.-> agent_prompt_manager_storage
    agent_server_routes_routes_assets -.-> agent_tools
    agent_server_routes_routes_assets -.-> agent_prompt_manager_storage
    agent_server_routes_routes_assets -.-> agent_tools
    agent_server_routes_routes_background -.-> agent_server_auth
    agent_server_routes_routes_background -.-> agent_jsonl_history
    agent_server_routes_routes_background --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_background --> agent_server_routes__errors
    agent_server_routes_routes_background -.-> agent_orchestration
    agent_server_routes_routes_background -.-> agent_orchestration
    agent_server_routes_routes_background -.-> agent_async_executor
    agent_server_routes_routes_business_dashboard -.-> agent_server_auth
    agent_server_routes_routes_business_dashboard -.-> agent_monitoring_tracing
    agent_server_routes_routes_business_dashboard --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_business_dashboard -.-> agent_logging_utils
    agent_server_routes_routes_business_dashboard --> agent_server_routes__errors
    agent_server_routes_routes_business_dashboard -.-> agent_monitoring_business_metrics
    agent_server_routes_routes_business_dashboard -.-> agent_monitoring_business_metrics
    agent_server_routes_routes_business_dashboard -.-> agent_monitoring_business_metrics
    agent_server_routes_routes_business_dashboard -.-> agent_monitoring_business_metrics
    agent_server_routes_routes_business_dashboard -.-> agent_monitoring_business_metrics
    agent_server_routes_routes_capabilities --> agent_server_routes__errors
    agent_server_routes_routes_capabilities -.-> agent_capregistry
    agent_server_routes_routes_capabilities -.-> agent_security_tenant
    agent_server_routes_routes_capabilities -.-> agent_server_auth
    agent_server_routes_routes_capabilities -.-> agent_capregistry_skillsearch
    agent_server_routes_routes_changes -.-> agent_server_auth
    agent_server_routes_routes_changes --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_changes --> agent_server_routes__errors
    agent_server_routes_routes_changes -.-> agent_context
    agent_server_routes_routes_changes --> agent
    agent_server_routes_routes_changes --> agent
    agent_server_routes_routes_changes --> agent
    agent_server_routes_routes_changes --> agent
    agent_server_routes_routes_dashboard -.-> agent_server_auth
    agent_server_routes_routes_dashboard -.-> agent_monitoring_tracing
    agent_server_routes_routes_dashboard -.-> agent_monitoring_metrics
    agent_server_routes_routes_dashboard -.-> agent_health_assessor
    agent_server_routes_routes_dashboard --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_dashboard -.-> agent_logging_utils
    agent_server_routes_routes_dashboard -.-> agent_cognitive_failure_analysis
    agent_server_routes_routes_dashboard -.-> agent_monitoring_tracing
    agent_server_routes_routes_dashboard -.-> agent_monitoring_tracing
    agent_server_routes_routes_feedback -.-> agent_server_auth
    agent_server_routes_routes_feedback -.-> agent_logging_utils
    agent_server_routes_routes_feedback --> agent_server_routes__errors
    agent_server_routes_routes_feedback -.-> agent_feedback
    agent_server_routes_routes_feedback -.-> agent_feedback
    agent_server_routes_routes_feedback -.-> agent_feedback
    agent_server_routes_routes_feedback -.-> agent_feedback
    agent_server_routes_routes_feedback -.-> agent_feedback
    agent_server_routes_routes_feedback -.-> agent_feedback
    agent_server_routes_routes_feedback -.-> agent_feedback
    agent_server_routes_routes_feedback -.-> agent_feedback
    agent_server_routes_routes_goal -.-> agent_server_auth
    agent_server_routes_routes_goal --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_goal --> agent_server_routes__errors
    agent_server_routes_routes_goal -.-> agent_context
    agent_server_routes_routes_health -.-> agent_server_auth
    agent_server_routes_routes_health -.-> agent_health_health_score
    agent_server_routes_routes_health -.-> agent_logging_utils
    agent_server_routes_routes_health -.-> agent_utils_singleton_manager
    agent_server_routes_routes_health -.-> agent_monitoring_alert_manager
    agent_server_routes_routes_health -.-> agent_monitoring_alert_manager
    agent_server_routes_routes_health -.-> agent_task_scheduler
    agent_server_routes_routes_health -.-> agent_prometheus_exporter
    agent_server_routes_routes_knowledge -.-> agent_knowledge
    agent_server_routes_routes_knowledge -.-> agent_knowledge_links_index
    agent_server_routes_routes_knowledge -.-> agent_knowledge_lint
    agent_server_routes_routes_knowledge -.-> agent_server_auth
    agent_server_routes_routes_knowledge --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_knowledge -.-> agent_api_envelope
    agent_server_routes_routes_knowledge --> agent_server_routes__errors
    agent_server_routes_routes_knowledge -.-> agent_knowledge_batch_import
    agent_server_routes_routes_knowledge -.-> agent_topics
    agent_server_routes_routes_knowledge -.-> agent_tool_router_reranker
    agent_server_routes_routes_liveshare --> agent
    agent_server_routes_routes_liveshare -.-> agent_server_auth
    agent_server_routes_routes_liveshare --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_llm_gate -.-> agent_server_auth
    agent_server_routes_routes_llm_gate --> agent_server_routes__errors
    agent_server_routes_routes_llm_gate --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_llm_gate --> agent
    agent_server_routes_routes_llm_monitor -.-> agent_server_auth
    agent_server_routes_routes_llm_monitor --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_llm_monitor --> agent_server_routes__errors
    agent_server_routes_routes_logging -.-> agent_server_auth
    agent_server_routes_routes_logging -.-> agent_monitoring_tracing
    agent_server_routes_routes_logging -.-> agent_monitoring_metrics
    agent_server_routes_routes_logging -.-> agent_monitoring_performance
    agent_server_routes_routes_logging -.-> agent_monitoring_prometheus
    agent_server_routes_routes_logging -.-> agent_health_assessor
    agent_server_routes_routes_logging -.-> agent_tools
    agent_server_routes_routes_logging --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_logging -.-> agent_monitoring_sensitive_data_filter
    agent_server_routes_routes_logging -.-> agent_logging_utils
    agent_server_routes_routes_logging -.-> agent_utils_singleton_manager
    agent_server_routes_routes_logging -.-> agent_monitoring_replay_storage
    agent_server_routes_routes_logging -.-> agent_error_reporting_config
    agent_server_routes_routes_logging -.-> agent_monitoring_alert_evaluator
    agent_server_routes_routes_logging -.-> agent_alarms_rules
    agent_server_routes_routes_logging -.-> agent_llm_key
    agent_server_routes_routes_logging -.-> agent_monitoring_prometheus
    agent_server_routes_routes_logging -.-> agent_log_system_storage
    agent_server_routes_routes_logging -.-> agent_monitoring_loki
    agent_server_routes_routes_logging -.-> agent_monitoring_loki
    agent_server_routes_routes_logging -.-> agent_monitoring_loki
    agent_server_routes_routes_logging -.-> agent_monitoring_tracing
    agent_server_routes_routes_logging -.-> agent_monitoring_tracing
    agent_server_routes_routes_memory_import -.-> agent_api_envelope
    agent_server_routes_routes_memory_import -.-> agent_memory_import
    agent_server_routes_routes_memory_import -.-> agent_memory_import_models
    agent_server_routes_routes_memory_import -.-> agent_server_auth
    agent_server_routes_routes_memory_import --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_memory_import -.-> agent_memory_import_readers
    agent_server_routes_routes_memory_import -.-> agent_memory_import_readers
    agent_server_routes_routes_memory_import -.-> agent_memory_import_readers
    agent_server_routes_routes_memory_import -.-> agent_memory_import
    agent_server_routes_routes_memory_sessions -.-> agent_api_envelope
    agent_server_routes_routes_memory_sessions -.-> agent_memory_import
    agent_server_routes_routes_memory_sessions -.-> agent_memory_import_models
    agent_server_routes_routes_memory_sessions -.-> agent_server_auth
    agent_server_routes_routes_memory_sessions --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_plan_mode -.-> agent_server_auth
    agent_server_routes_routes_plan_mode --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_plan_mode --> agent_server_routes__errors
    agent_server_routes_routes_plan_mode -.-> agent_context
    agent_server_routes_routes_plan_mode -.-> agent_context
    agent_server_routes_routes_process_distill -.-> agent_server_auth
    agent_server_routes_routes_process_distill --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_process_distill --> agent_server_routes__errors
    agent_server_routes_routes_process_distill -.-> agent_process_distill_service
    agent_server_routes_routes_replay -.-> agent_server_auth
    agent_server_routes_routes_replay -.-> agent_monitoring_replay_storage
    agent_server_routes_routes_replay -.-> agent_logging_utils
    agent_server_routes_routes_semantic_config -.-> agent_logging_utils
    agent_server_routes_routes_semantic_config -.-> agent_server_auth
    agent_server_routes_routes_semantic_config --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_semantic_config --> agent_server_routes__errors
    agent_server_routes_routes_semantic_config -.-> agent_orchestrator_orchestrator
    agent_server_routes_routes_semantic_config -.-> agent_orchestrator_orchestrator
    agent_server_routes_routes_semantic_config -.-> agent_monitoring_metrics
    agent_server_routes_routes_semantic_config -.-> agent_monitoring_metrics
    agent_server_routes_routes_session_import --> agent
    agent_server_routes_routes_session_import -.-> agent_server_auth
    agent_server_routes_routes_session_import --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_session_insight -.-> agent_server_auth
    agent_server_routes_routes_session_insight --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_session_insight --> agent_server_routes__errors
    agent_server_routes_routes_session_insight -.-> agent_context
    agent_server_routes_routes_session_insight -.-> agent_context
    agent_server_routes_routes_session_insight --> agent
    agent_server_routes_routes_session_insight --> agent
    agent_server_routes_routes_session_insight --> agent
    agent_server_routes_routes_session_search --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_session_search -.-> agent_context
    agent_server_routes_routes_settings -.-> agent_security
    agent_server_routes_routes_settings -.-> agent_security_actor_matrix
    agent_server_routes_routes_settings -.-> agent_server_auth
    agent_server_routes_routes_settings -.-> agent_settings
    agent_server_routes_routes_settings -.-> agent_settings_registry
    agent_server_routes_routes_settings -.-> agent_settings_resolver
    agent_server_routes_routes_settings -.-> agent_settings_service
    agent_server_routes_routes_settings -.-> agent_ui_panels_schema
    agent_server_routes_routes_settings -.-> agent_utils
    agent_server_routes_routes_settings -.-> agent_security_approval_session
    agent_server_routes_routes_settings -.-> agent_settings_registry
    agent_server_routes_routes_settings -.-> agent_settings_unlock
    agent_server_routes_routes_settings -.-> agent_settings
    agent_server_routes_routes_settings -.-> agent_settings
    agent_server_routes_routes_settings --> agent
    agent_server_routes_routes_settings --> agent
    agent_server_routes_routes_skills_mgmt -.-> agent_server_auth
    agent_server_routes_routes_skills_mgmt --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_skills_mgmt -.-> agent_state_manager
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_exceptions
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_reviewer
    agent_server_routes_routes_skills_mgmt -.-> agent_audit_ui_middleware
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_transform
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_transform
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_transform
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_transform
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_transform_register
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_transform_register
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_skill_manager
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_native_functions
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_capability_cards
    agent_server_routes_routes_skills_mgmt -.-> agent_state_manager
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_transform_queue
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_transform_jobs
    agent_server_routes_routes_skills_mgmt -.-> agent_audit
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_transform_queue
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_transform_queue
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_transform_queue
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_transform_rewrite
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_claude_import
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_claude_import
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_enhancer
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_models
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_memory_abstractor
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_categorizer
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_node_sandbox
    agent_server_routes_routes_skills_mgmt -.-> agent_skills_mgmt_offline_evolver
    agent_server_routes_routes_subagent -.-> agent_server_auth
    agent_server_routes_routes_subagent --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_subagent -.-> agent_api_envelope
    agent_server_routes_routes_subagent -.-> agent_subagent_delegation_history
    agent_server_routes_routes_subagent -.-> agent_subagent_task_board
    agent_server_routes_routes_subagent -.-> agent_subagent_peers
    agent_server_routes_routes_subagent -.-> agent_subagent_offline_pack
    agent_server_routes_routes_subagent -.-> agent_subagent_rounds
    agent_server_routes_routes_subagent -.-> agent_subagent_memory_broker
    agent_server_routes_routes_subagent -.-> agent_subagent_credentials
    agent_server_routes_routes_subagent -.-> agent_subagent_bundle
    agent_server_routes_routes_subagent -.-> agent_subagent_dependencies
    agent_server_routes_routes_subagent -.-> agent_subagent_llm_factory
    agent_server_routes_routes_subagent -.-> agent_subagent_role_templates
    agent_server_routes_routes_subagent -.-> agent_topics
    agent_server_routes_routes_subagent -.-> agent_subagent_autonomy_gate
    agent_server_routes_routes_subagent -.-> agent_subagent_delegation
    agent_server_routes_routes_subagent -.-> agent_subagent_rounds
    agent_server_routes_routes_subagent -.-> agent_subagent_channel
    agent_server_routes_routes_subagent -.-> agent_subagent_local_inference
    agent_server_routes_routes_subagent -.-> agent_lines
    agent_server_routes_routes_subagent -.-> agent_lines
    agent_server_routes_routes_subagent -.-> agent_subagent_assembly
    agent_server_routes_routes_subagent -.-> agent_tools_subagent_tools
    agent_server_routes_routes_subagent -.-> agent_subagent_llm_factory
    agent_server_routes_routes_subagent -.-> agent_subagent_llm_factory
    agent_server_routes_routes_subagent -.-> agent_subagent_role_prompt_library
    agent_server_routes_routes_subagent -.-> agent_subagent_role_templates
    agent_server_routes_routes_subagent -.-> agent_tools_subagent_tools
    agent_server_routes_routes_subagent -.-> agent_subagent_readonly_policy
    agent_server_routes_routes_subagent -.-> agent_lines
    agent_server_routes_routes_subagent -.-> agent_subagent_fork_context
    agent_server_routes_routes_subagent -.-> agent_subagent_offline_pack
    agent_server_routes_routes_subagent -.-> agent_subagent_offline_pack_build
    agent_server_routes_routes_subagent -.-> agent_subagent_offline_pack
    agent_server_routes_routes_subagent -.-> agent_subagent_offline_pack_build
    agent_server_routes_routes_subagent -.-> agent_subagent_offline_pack
    agent_server_routes_routes_subagent -.-> agent_subagent_offline_pack_build
    agent_server_routes_routes_subagent -.-> agent_subagent_bundle
    agent_server_routes_routes_subagent -.-> agent_subagent_callback_channel
    agent_server_routes_routes_subagent -.-> agent_subagent_runs
    agent_server_routes_routes_subagent -.-> agent_subagent_runs
    agent_server_routes_routes_subagent -.-> agent_subagent_runs
    agent_server_routes_routes_subagent -.-> agent_subagent_resume
    agent_server_routes_routes_subagent -.-> agent_subagent_task_board
    agent_server_routes_routes_subagent -.-> agent_subagent_task_board
    agent_server_routes_routes_subagent -.-> agent_subagent_task_board
    agent_server_routes_routes_subagent -.-> agent_subagent_task_board
    agent_server_routes_routes_subagent -.-> agent_subagent_task_board
    agent_server_routes_routes_subagent -.-> agent_subagent_task_board
    agent_server_routes_routes_subagent -.-> agent_subagent_task_board
    agent_server_routes_routes_subagent -.-> agent_subagent_capabilities
    agent_server_routes_routes_subagent -.-> agent_subagent
    agent_server_routes_routes_subagent -.-> agent_subagent
    agent_server_routes_routes_subagent -.-> agent_subagent
    agent_server_routes_routes_subagent -.-> agent_subagent
    agent_server_routes_routes_subagent -.-> agent_subagent
    agent_server_routes_routes_subagent -.-> agent_subagent
    agent_server_routes_routes_subagent -.-> agent_subagent
    agent_server_routes_routes_subagent -.-> agent_subagent
    agent_server_routes_routes_subagent -.-> agent_subagent_bundle
    agent_server_routes_routes_subagent -.-> agent_subagent_dependencies
    agent_server_routes_routes_subagent -.-> agent_subagent_llm_factory
    agent_server_routes_routes_subagent -.-> agent_audit_facade
    agent_server_routes_routes_subagent -.-> agent_subagent_dependencies
    agent_server_routes_routes_subagent -.-> agent_subagent_role_templates
    agent_server_routes_routes_subagent -.-> agent_subagent_llm_factory
    agent_server_routes_routes_subagent -.-> agent_subagent_container
    agent_server_routes_routes_subagent -.-> agent_tools_subagent_tools
    agent_server_routes_routes_subagent -.-> agent_subagent_llm_factory
    agent_server_routes_routes_subagent -.-> agent_subagent_role_templates
    agent_server_routes_routes_subagent -.-> agent_subagent_bundle
    agent_server_routes_routes_system_prompt --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_system_prompt --> agent_server_routes__errors
    agent_server_routes_routes_system_prompt -.-> agent_server_auth
    agent_server_routes_routes_system_prompt -.-> agent_system_prompt_config
    agent_server_routes_routes_system_prompt -.-> agent_system_prompt_manager
    agent_server_routes_routes_system_prompt -.-> agent_system_prompt_manager
    agent_server_routes_routes_system_prompt -.-> agent_system_prompt_manager
    agent_server_routes_routes_takeaway -.-> agent_logging_utils
    agent_server_routes_routes_takeaway -.-> agent_server_auth
    agent_server_routes_routes_takeaway --> agent_server_routes__errors
    agent_server_routes_routes_takeaway --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_takeaway -.-> agent_subagent
    agent_server_routes_routes_takeaway -.-> agent_subagent_takeaway_build
    agent_server_routes_routes_takeaway --> agent_server_routes_routes_subagent
    agent_server_routes_routes_takeaway -.-> agent_subagent_credentials
    agent_server_routes_routes_takeaway -.-> agent_subagent
    agent_server_routes_routes_takeaway -.-> agent_subagent
    agent_server_routes_routes_tasks -.-> agent_server_auth
    agent_server_routes_routes_tasks --> agent_server_routes__errors
    agent_server_routes_routes_tasks --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_tasks -.-> agent_tasks
    agent_server_routes_routes_tasks -.-> agent_tasks
    agent_server_routes_routes_ui_guard -.-> agent_server_auth
    agent_server_routes_routes_ui_guard --> agent_server_routes__errors
    agent_server_routes_routes_ui_guard --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_ui_guard -.-> agent_ui_guard
    agent_server_routes_routes_ui_panels -.-> agent_security
    agent_server_routes_routes_ui_panels -.-> agent_security_actor_matrix
    agent_server_routes_routes_ui_panels -.-> agent_server_auth
    agent_server_routes_routes_ui_panels --> agent_server_routes__errors
    agent_server_routes_routes_ui_panels -.-> agent_security_tenant
    agent_server_routes_routes_ui_panels -.-> agent_security_tenant
    agent_server_routes_routes_ui_panels -.-> agent_ui_panels
    agent_server_routes_routes_ui_panels -.-> agent_self_healing
    agent_server_routes_routes_ui_panels -.-> agent_self_healing_levels
    agent_server_routes_routes_ui_panels -.-> agent_monitoring_insights
    agent_server_routes_routes_ui_panels -.-> agent_monitoring_insights
    agent_server_routes_routes_ui_panels -.-> agent_ui_panels_schema
    agent_server_routes_routes_ui_panels -.-> agent_guardrails
    agent_server_routes_routes_ui_panels -.-> agent_guardrails_boundary_words
    agent_server_routes_routes_ui_panels -.-> agent_descriptors_registry
    agent_server_routes_routes_ui_panels -.-> agent_security_governance_bridge
    agent_server_routes_routes_ui_panels -.-> agent_observability_events
    agent_server_routes_routes_ui_panels -.-> agent_audit_facade
    agent_server_routes_routes_ui_panels -.-> agent_security
    agent_server_routes_routes_ui_panels --> agent_server_routes
    agent_server_routes_routes_ui_panels -.-> agent_security
    agent_server_routes_routes_ui_panels -.-> agent_security
    agent_server_routes_routes_ui_panels --> agent_server_routes
    agent_server_routes_routes_ui_panels -.-> agent_security
    agent_server_routes_routes_units --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_units --> agent_server_routes__errors
    agent_server_routes_routes_units -.-> agent_monitoring
    agent_server_routes_routes_visual_workflows -.-> agent_server_auth
    agent_server_routes_routes_visual_workflows --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_visual_workflows --> agent_server_routes__errors
    agent_server_routes_routes_voice -.-> agent_context
    agent_server_routes_routes_voice -.-> agent_server_auth
    agent_server_routes_routes_voice --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_voice -.-> agent_voice
    agent_server_routes_routes_work_mode -.-> agent_server_auth
    agent_server_routes_routes_work_mode --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_work_mode --> agent_server_routes__errors
    agent_server_routes_routes_work_mode -.-> agent_context
    agent_server_routes_routes_workflow_learning -.-> agent_server_auth
    agent_server_routes_routes_workflow_learning -.-> agent_api_envelope
    agent_server_routes_routes_workflow_learning --> agent_server_routes_tracing_decorator
    agent_server_routes_routes_workflow_learning -.-> agent_state_manager
    agent_server_routes_routes_workflow_learning -.-> agent_workflow_learning
    agent_server_routes_routes_workflow_learning -.-> agent_workflow_learning_skill_converter
    agent_server_routes_routes_workflow_learning -.-> agent_workflow_learning_models
    agent_server_routes_routes_workflow_learning -.-> agent_capregistry_invoke
    agent_server_routes_routes_workflow_learning -.-> agent_workflow_learning
    agent_server_routes_routes_workflow_learning -.-> agent_workflow_learning
    agent_server_routes_routes_workflow_learning -.-> agent_workflow_learning_review
    agent_server_routes_routes_workflow_learning -.-> agent_workflow_learning_review
    agent_server_routes_routes_workflow_learning -.-> agent_workflow_learning
    agent_server_routes_routes_workflow_learning -.-> agent_workflow_learning_validator
    agent_server_routes_routes_workflow_learning -.-> agent_workflow_learning_review
    agent_server_routes_routes_workflow_learning -.-> agent_workflow_learning_review
    agent_server_routes_routes_workflow_learning -.-> agent_state_manager
    agent_server_routes_routes_workflow_learning -.-> agent_state_manager
    agent_server_routes_tracing_decorator -.-> agent_monitoring_tracing
    agent_server_routes_tracing_decorator -.-> agent_logging_utils
    agent_server_routes_tracing_middleware -.-> agent_monitoring_tracing
    agent_session_import -.-> agent_memory_import_readers
    agent_session_import -.-> agent_memory_import_readers
    agent_session_inbox -.-> agent_tasks
    agent_session_manager -.-> agent_context_plan_mode
    agent_session_manager -.-> agent_context_ask
    agent_session_manager -.-> agent_context_goal
    agent_session_manager -.-> agent_context_work_mode
    agent_session_manager --> agent
    agent_session_manager --> agent
    agent_session_manager -.-> agent_context
    agent_session_manager --> agent
    agent_session_manager -.-> agent_observability_trace_v2
    agent_session_manager --> agent
    agent_session_turns -.-> agent_audit_facade
    agent_session_usage -.-> agent_observability
    agent_settings --> agent_settings_masking
    agent_settings --> agent_settings_overrides
    agent_settings --> agent_settings_registry
    agent_settings_bootstrap --> agent_settings_overrides
    agent_settings_bootstrap --> agent_settings_registry
    agent_settings_bootstrap --> agent_settings_resolver
    agent_settings_feature_flags -.-> agent_audit_facade
    agent_settings_feature_flags --> agent_settings_overrides
    agent_settings_feature_flags --> agent_settings_resolver
    agent_settings_masking -.-> agent_utils_sensitive_data_filter
    agent_settings_registry -.-> agent_monitoring_observability_config
    agent_settings_registry -.-> agent_monitoring_observability_config
    agent_settings_resolver --> agent_settings
    agent_settings_resolver --> agent_settings_overrides
    agent_settings_resolver --> agent_settings_registry
    agent_settings_resolver -.-> agent_monitoring_observability_config
    agent_settings_resolver -.-> agent_monitoring_observability_config
    agent_settings_resolver -.-> agent_monitoring_observability_config
    agent_settings_service -.-> agent_security_actor_matrix
    agent_settings_service --> agent_settings
    agent_settings_service --> agent_settings_overrides
    agent_settings_service --> agent_settings_registry
    agent_settings_service --> agent_settings_resolver
    agent_settings_service -.-> agent_audit_facade
    agent_settings_service -.-> agent_audit_facade
    agent_settings_service -.-> agent_audit_facade
    agent_settings_service -.-> agent_observability_events
    agent_settings_unlock -.-> agent_env_config_manager
    agent_settings_unlock --> agent_settings_overrides
    agent_settings_unlock --> agent_settings_resolver
    agent_skills_mgmt_approval -.-> agent_security_approval_guard
    agent_skills_mgmt_approval -.-> agent_security_governance_bridge
    agent_skills_mgmt_approval -.-> agent_observability
    agent_skills_mgmt_approval -.-> agent_audit
    agent_skills_mgmt_approval -.-> agent_observability
    agent_skills_mgmt_approval -.-> agent_observability
    agent_skills_mgmt_assessor -.-> agent_code_review
    agent_skills_mgmt_assessor -.-> agent_extensions_security_checker
    agent_skills_mgmt_assessor -.-> agent_extensions_base
    agent_skills_mgmt_bm25_searcher -.-> agent_logging_utils
    agent_skills_mgmt_claude_import -.-> agent_logging_utils
    agent_skills_mgmt_cleanup -.-> agent_logging_utils
    agent_skills_mgmt_cleanup -.-> agent_extensions_base
    agent_skills_mgmt_cleanup -.-> agent_extensions_store
    agent_skills_mgmt_cleanup_scheduler -.-> agent_logging_utils
    agent_skills_mgmt_cleanup_scheduler -.-> agent_state_manager
    agent_skills_mgmt_cleanup_scheduler -.-> agent_config
    agent_skills_mgmt_cleanup_scheduler -.-> agent_scheduling
    agent_skills_mgmt_cleanup_scheduler -.-> agent_scheduling
    agent_skills_mgmt_conflict_auto -.-> agent_logging_utils
    agent_skills_mgmt_conflict_auto --> agent_skills_mgmt
    agent_skills_mgmt_conflict_auto --> agent_skills_mgmt_service
    agent_skills_mgmt_conflict_auto -.-> agent_task_scheduler
    agent_skills_mgmt_conflict_auto -.-> agent_state_manager
    agent_skills_mgmt_conflict_auto -.-> agent_extensions_base
    agent_skills_mgmt_conflict_auto -.-> agent_audit
    agent_skills_mgmt_context_injector -.-> agent_logging_utils
    agent_skills_mgmt_creator -.-> agent_error_handler
    agent_skills_mgmt_creator -.-> agent_extensions_market
    agent_skills_mgmt_enhancer -.-> agent_audit
    agent_skills_mgmt_enhancer -.-> agent_feedback
    agent_skills_mgmt_evaluator -.-> agent_feedback
    agent_skills_mgmt_evolution_scheduler -.-> agent_learning_metrics
    agent_skills_mgmt_evolution_scheduler --> agent_skills_mgmt_service
    agent_skills_mgmt_evolution_scheduler -.-> agent_task_scheduler
    agent_skills_mgmt_evolution_scheduler -.-> agent_task_scheduler
    agent_skills_mgmt_exceptions -.-> agent_logging_utils
    agent_skills_mgmt_executor -.-> agent_logging_utils
    agent_skills_mgmt_executor -.-> agent_utils
    agent_skills_mgmt_executor -.-> agent_audit_chain
    agent_skills_mgmt_executor -.-> agent_audit_facade
    agent_skills_mgmt_executor -.-> agent_tool_gate
    agent_skills_mgmt_experience_index -.-> agent_logging_utils
    agent_skills_mgmt_experience_index -.-> agent_topics
    agent_skills_mgmt_experience_index --> agent_skills_mgmt_bm25_searcher
    agent_skills_mgmt_experience_index --> agent_skills_mgmt_vector_adapter
    agent_skills_mgmt_feedback_agent --> agent_skills_mgmt_service
    agent_skills_mgmt_feedback_agent --> agent_skills_mgmt_reviewer
    agent_skills_mgmt_feedback_agent -.-> agent_task_scheduler
    agent_skills_mgmt_feedback_agent -.-> agent_task_scheduler
    agent_skills_mgmt_few_shot_injector -.-> agent_logging_utils
    agent_skills_mgmt_file_store -.-> agent_logging_utils
    agent_skills_mgmt_git_sync -.-> agent_utils
    agent_skills_mgmt_index_cache -.-> agent_logging_utils
    agent_skills_mgmt_layered --> agent_skills_mgmt_capability_cards
    agent_skills_mgmt_layered --> agent_skills_mgmt_skill_md_schema
    agent_skills_mgmt_learning_scheduler --> agent_skills_mgmt_feedback_agent
    agent_skills_mgmt_learning_scheduler --> agent_skills_mgmt_evolution_scheduler
    agent_skills_mgmt_learning_scheduler --> agent_skills_mgmt_lifecycle
    agent_skills_mgmt_learning_scheduler -.-> agent_learning_behavior_drift
    agent_skills_mgmt_learning_scheduler --> agent_skills_mgmt_feedback_agent
    agent_skills_mgmt_learning_scheduler --> agent_skills_mgmt_evolution_scheduler
    agent_skills_mgmt_learning_scheduler --> agent_skills_mgmt_lifecycle
    agent_skills_mgmt_learning_scheduler -.-> agent_learning_behavior_drift
    agent_skills_mgmt_learning_scheduler -.-> agent_task_scheduler
    agent_skills_mgmt_lifecycle -.-> agent_logging_utils
    agent_skills_mgmt_lifecycle --> agent_skills_mgmt_service
    agent_skills_mgmt_lifecycle -.-> agent_task_scheduler
    agent_skills_mgmt_lifecycle -.-> agent_task_scheduler
    agent_skills_mgmt_lineage -.-> agent_audit
    agent_skills_mgmt_loader -.-> agent_logging_utils
    agent_skills_mgmt_loader -.-> agent_monitoring_prometheus
    agent_skills_mgmt_log_archiver -.-> agent_utils_cross_process_lock
    agent_skills_mgmt_mcp_adapter -.-> agent_timeout_budget
    agent_skills_mgmt_mcp_adapter -.-> agent_timeout_budget
    agent_skills_mgmt_memory_abstractor -.-> agent_state_manager
    agent_skills_mgmt_memory_abstractor -.-> agent_workflow_learning_service
    agent_skills_mgmt_memory_abstractor -.-> agent_feedback_collector
    agent_skills_mgmt_memory_abstractor -.-> agent_memory_long_term_memory
    agent_skills_mgmt_memory_abstractor --> agent_skills_mgmt_transform_learning
    agent_skills_mgmt_meta_editor -.-> agent_logging_utils
    agent_skills_mgmt_native_functions -.-> agent_tools
    agent_skills_mgmt_native_functions --> agent_skills_mgmt_capability_cards
    agent_skills_mgmt_native_functions --> agent_skills_mgmt_transform_compare
    agent_skills_mgmt_native_functions --> agent_skills_mgmt_transform_compare
    agent_skills_mgmt_native_functions --> agent_skills_mgmt_overlap_vector
    agent_skills_mgmt_negative_intent_detector -.-> agent_logging_utils
    agent_skills_mgmt_node_sandbox -.-> agent_utils
    agent_skills_mgmt_node_sandbox -.-> agent_state_manager
    agent_skills_mgmt_observability -.-> agent_monitoring_business_metrics
    agent_skills_mgmt_observability -.-> agent_monitoring_tracing
    agent_skills_mgmt_offline_evolver -.-> agent_logging_utils
    agent_skills_mgmt_offline_evolver -.-> agent_task_scheduler
    agent_skills_mgmt_offline_evolver -.-> agent_task_scheduler
    agent_skills_mgmt_overlap_vector --> agent_skills_mgmt_transform_compare
    agent_skills_mgmt_precipitate -.-> agent_logging_utils
    agent_skills_mgmt_precipitate -.-> agent_learning_metrics
    agent_skills_mgmt_precipitate --> agent_skills_mgmt_memory_abstractor
    agent_skills_mgmt_precipitate -.-> agent_task_scheduler
    agent_skills_mgmt_precipitate -.-> agent_task_scheduler
    agent_skills_mgmt_registry -.-> agent_logging_utils
    agent_skills_mgmt_registry --> agent_skills_mgmt_enhancer
    agent_skills_mgmt_registry --> agent_skills_mgmt_service
    agent_skills_mgmt_reranker -.-> agent_logging_utils
    agent_skills_mgmt_review_gate -.-> agent_audit
    agent_skills_mgmt_searcher -.-> agent_logging_utils
    agent_skills_mgmt_service -.-> agent_health_dashboard
    agent_skills_mgmt_service --> agent_skills_mgmt_cleanup
    agent_skills_mgmt_service --> agent_skills_mgmt_cleanup
    agent_skills_mgmt_service --> agent_skills_mgmt_cleanup
    agent_skills_mgmt_service --> agent_skills_mgmt_cleanup
    agent_skills_mgmt_service -.-> agent_descriptors_backfill
    agent_skills_mgmt_service -.-> agent_descriptors_backfill
    agent_skills_mgmt_service -.-> agent_audit
    agent_skills_mgmt_service -.-> agent_audit
    agent_skills_mgmt_service -.-> agent_code_review
    agent_skills_mgmt_service -.-> agent_extensions_security_checker
    agent_skills_mgmt_service -.-> agent_audit
    agent_skills_mgmt_service -.-> agent_feedback
    agent_skills_mgmt_service -.-> agent_env_config_manager
    agent_skills_mgmt_service -.-> agent_audit
    agent_skills_mgmt_service -.-> agent_feedback
    agent_skills_mgmt_skill_manager -.-> agent_logging_utils
    agent_skills_mgmt_skill_manager --> agent_skills_mgmt_layered
    agent_skills_mgmt_store --> agent_skills_mgmt_registry
    agent_skills_mgmt_transform_apply -.-> agent_ingestion_rewrite
    agent_skills_mgmt_transform_compare --> agent_skills_mgmt_capability_cards
    agent_skills_mgmt_transform_facets --> agent_skills_mgmt_capability_cards
    agent_skills_mgmt_transform_jobs -.-> agent_ingestion_rewrite
    agent_skills_mgmt_transform_learning --> agent_skills_mgmt_transform
    agent_skills_mgmt_transform_reconcile -.-> agent_ingestion
    agent_skills_mgmt_transform_reconcile --> agent_skills_mgmt_transform
    agent_skills_mgmt_transform_register --> agent_skills_mgmt_file_store
    agent_skills_mgmt_transform_register -.-> agent_state_manager
    agent_skills_mgmt_transform_register -.-> agent_workflow_learning_models
    agent_skills_mgmt_transform_register -.-> agent_state_manager
    agent_skills_mgmt_transform_register -.-> agent_state_manager
    agent_skills_mgmt_transform_register -.-> agent_state_manager
    agent_skills_mgmt_transform_rewrite -.-> agent_env_config_manager
    agent_skills_mgmt_transform_rewrite --> agent_skills_mgmt_service
    agent_skills_mgmt_vector_adapter -.-> agent_logging_utils
    agent_state_manager --> agent_logging_utils
    agent_state_manager -.-> agent_utils_singleton_manager
    agent_state_manager -.-> agent_skills_mgmt
    agent_state_manager -.-> agent_workflow_learning
    agent_subagent --> agent_subagent_container
    agent_subagent --> agent_subagent_lifecycle
    agent_subagent --> agent_subagent_sandbox
    agent_subagent --> agent_subagent_barrier
    agent_subagent --> agent_subagent_channel
    agent_subagent --> agent_subagent_collection
    agent_subagent --> agent_subagent_credentials
    agent_subagent --> agent_subagent_delegation
    agent_subagent --> agent_subagent_executor
    agent_subagent --> agent_subagent_toolset
    agent_subagent_assembly --> agent_subagent_toolset
    agent_subagent_assembly -.-> agent_lines
    agent_subagent_assembly -.-> agent_lines
    agent_subagent_assembly -.-> agent_lines
    agent_subagent_assembly --> agent_subagent_readonly_policy
    agent_subagent_assembly --> agent_subagent_runtime_tool_decls
    agent_subagent_assembly -.-> agent_lines
    agent_subagent_assembly -.-> agent_skills_mgmt_loader
    agent_subagent_assembly -.-> agent_prompt_manager_roles
    agent_subagent_assembly --> agent_subagent_default_tools
    agent_subagent_assembly -.-> agent_lines
    agent_subagent_assembly -.-> agent_lines
    agent_subagent_autonomy_gate -.-> agent_autonomy
    agent_subagent_bundle --> agent_subagent_channel
    agent_subagent_bundle --> agent_subagent_container
    agent_subagent_bundle --> agent_subagent_credentials
    agent_subagent_bundle --> agent_subagent_executor
    agent_subagent_bundle --> agent_subagent_dependencies
    agent_subagent_bundle --> agent_subagent_container_backend
    agent_subagent_callback_channel --> agent_subagent_credentials
    agent_subagent_callback_channel --> agent_subagent_delegation_history
    agent_subagent_capabilities --> agent_subagent_cognitive_loop
    agent_subagent_capabilities --> agent_subagent_local_inference
    agent_subagent_capabilities --> agent_subagent_llm_factory
    agent_subagent_capabilities -.-> agent_settings_registry
    agent_subagent_cognitive_loop --> agent_subagent_channel
    agent_subagent_cognitive_loop --> agent_subagent_cognitive_lessons
    agent_subagent_collection -.-> agent_security_actor_matrix
    agent_subagent_collection -.-> agent_cognitive_reflection
    agent_subagent_container --> agent_subagent_sandbox
    agent_subagent_container --> agent_subagent_delegation
    agent_subagent_container --> agent_subagent_executor
    agent_subagent_container --> agent_subagent_assembly
    agent_subagent_container --> agent_subagent_executor
    agent_subagent_container --> agent_subagent_memory_broker
    agent_subagent_container --> agent_subagent_autonomy_gate
    agent_subagent_container --> agent_subagent_container_backend
    agent_subagent_container --> agent_subagent_llm_factory
    agent_subagent_container --> agent_subagent_callback_channel
    agent_subagent_container --> agent_subagent_memory_broker
    agent_subagent_container --> agent_subagent_delegation_history
    agent_subagent_container --> agent_subagent_task_board
    agent_subagent_container -.-> agent_tasks
    agent_subagent_container --> agent_subagent_role_templates
    agent_subagent_container --> agent_subagent_memory_broker
    agent_subagent_container --> agent_subagent_credentials
    agent_subagent_container_backend --> agent_subagent_channel
    agent_subagent_container_backend -.-> agent_digestion_isolation
    agent_subagent_container_backend -.-> agent_digestion_isolation
    agent_subagent_delegation_history -.-> agent_jsonl_history
    agent_subagent_executor -.-> agent_security_actor_matrix
    agent_subagent_executor --> agent_subagent_barrier
    agent_subagent_executor --> agent_subagent_channel
    agent_subagent_executor --> agent_subagent_collection
    agent_subagent_executor --> agent_subagent_credentials
    agent_subagent_executor --> agent_subagent_delegation
    agent_subagent_executor --> agent_subagent_sandbox
    agent_subagent_executor --> agent_subagent_scoped_memory_gate
    agent_subagent_executor --> agent_subagent_toolset
    agent_subagent_executor --> agent_subagent_local_inference
    agent_subagent_executor --> agent_subagent_runs
    agent_subagent_executor --> agent_subagent_cognitive_loop
    agent_subagent_executor -.-> agent_memory_scoped_store
    agent_subagent_executor -.-> agent_memory_topic_policy
    agent_subagent_executor --> agent_subagent_runs
    agent_subagent_executor --> agent_subagent_callback_channel
    agent_subagent_executor --> agent_subagent_local_inference
    agent_subagent_executor --> agent_subagent_readonly_policy
    agent_subagent_executor -.-> agent_memory_broker
    agent_subagent_executor -.-> agent_memory_broker
    agent_subagent_executor -.-> agent_memory_scoped_store
    agent_subagent_executor -.-> agent_memory_scoped_store
    agent_subagent_executor --> agent_subagent_autonomy_gate
    agent_subagent_executor -.-> agent_observability_trace_v2
    agent_subagent_executor -.-> agent_observability_trace_v2
    agent_subagent_executor -.-> agent_observability_trace_v2
    agent_subagent_executor --> agent_subagent_cognitive_lessons
    agent_subagent_executor --> agent_subagent_autonomy_gate
    agent_subagent_executor -.-> agent_autonomy
    agent_subagent_executor --> agent_subagent_role_templates
    agent_subagent_executor --> agent_subagent_autonomy_gate
    agent_subagent_executor --> agent_subagent_runs
    agent_subagent_executor --> agent_subagent_callback_outbox
    agent_subagent_executor -.-> agent_audit_facade
    agent_subagent_fork_context -.-> agent_context
    agent_subagent_lifecycle --> agent_subagent_container
    agent_subagent_lifecycle --> agent_subagent_task_board
    agent_subagent_lifecycle --> agent_subagent_memory_broker
    agent_subagent_lifecycle --> agent_subagent_autonomy_gate
    agent_subagent_lifecycle --> agent_subagent_executor
    agent_subagent_lifecycle --> agent_subagent_callback_channel
    agent_subagent_lifecycle --> agent_subagent_executor
    agent_subagent_lifecycle --> agent_subagent_delegation_history
    agent_subagent_lifecycle --> agent_subagent_task_board
    agent_subagent_lifecycle -.-> agent_tasks
    agent_subagent_lifecycle --> agent_subagent_sandbox
    agent_subagent_llm_factory --> agent_subagent_callback_channel
    agent_subagent_llm_factory --> agent_subagent_credentials
    agent_subagent_llm_factory -.-> agent_llm_default
    agent_subagent_llm_factory -.-> agent_network_config
    agent_subagent_local_inference -.-> agent_memory_broker
    agent_subagent_mechanical -.-> agent_digestion_cases
    agent_subagent_mechanical -.-> agent_digestion_sandbox
    agent_subagent_memory_broker --> agent_subagent_memory_quota
    agent_subagent_memory_broker -.-> agent_memory_scoped_store
    agent_subagent_memory_broker -.-> agent_memory_scoped_store
    agent_subagent_memory_broker -.-> agent_memory_scoped_store
    agent_subagent_memory_broker -.-> agent_memory_scoped_store
    agent_subagent_memory_broker -.-> agent_memory_scoped_store
    agent_subagent_memory_quota -.-> agent_memory_quota
    agent_subagent_memory_quota -.-> agent_memory_quota
    agent_subagent_observability -.-> agent_logging_utils
    agent_subagent_observability -.-> agent_monitoring_business_metrics
    agent_subagent_offline_pack_build -.-> agent_utils
    agent_subagent_offline_pack_build --> agent_subagent_offline_pack
    agent_subagent_operation_rules -.-> agent_security_actor_matrix
    agent_subagent_operation_rules -.-> agent_lines_models
    agent_subagent_peer_local_handler --> agent_subagent_local_inference
    agent_subagent_peer_local_handler --> agent_subagent_tool_loop
    agent_subagent_peers --> agent_subagent_callback_outbox
    agent_subagent_peers --> agent_subagent_callback_channel
    agent_subagent_peers -.-> agent_task_scheduler
    agent_subagent_persistence --> agent_subagent_container
    agent_subagent_readonly_policy -.-> agent_response_workflows
    agent_subagent_readonly_policy -.-> agent_security_actor_matrix
    agent_subagent_readonly_policy --> agent_subagent_operation_rules
    agent_subagent_resume --> agent_subagent
    agent_subagent_resume -.-> agent_audit_facade
    agent_subagent_resume --> agent_subagent_delegation
    agent_subagent_resume --> agent_subagent_default_tools
    agent_subagent_resume --> agent_subagent_readonly_policy
    agent_subagent_resume --> agent_subagent_container
    agent_subagent_resume --> agent_subagent_llm_factory
    agent_subagent_resume --> agent_subagent_role_templates
    agent_subagent_resume --> agent_subagent_channel
    agent_subagent_resume -.-> agent_monitoring_tracing
    agent_subagent_resume --> agent_subagent_llm_factory
    agent_subagent_resume --> agent_subagent_local_inference
    agent_subagent_role_prompt_library --> agent_subagent_role_templates
    agent_subagent_role_prompt_library --> agent_subagent_role_prompt_templates
    agent_subagent_role_prompt_templates --> agent_subagent_role_templates
    agent_subagent_role_templates -.-> agent_prompt_manager_roles
    agent_subagent_runs -.-> agent_jsonl_history
    agent_subagent_runtime_tool_decls -.-> agent_lines_models
    agent_subagent_runtime_tool_decls -.-> agent_lines_models
    agent_subagent_sandbox -.-> agent_lines_models
    agent_subagent_sandbox -.-> agent_permission_system
    agent_subagent_sandbox -.-> agent_proc_tree
    agent_subagent_scoped_memory_gate --> agent_subagent_toolset
    agent_subagent_scoped_memory_gate -.-> agent_memory_scoped_store
    agent_subagent_scoped_memory_gate -.-> agent_memory_scoped_store
    agent_subagent_scoped_memory_gate -.-> agent_memory_quota
    agent_subagent_summarizer -.-> agent_logging_utils
    agent_subagent_takeaway --> agent_subagent
    agent_subagent_takeaway_backup --> agent_subagent
    agent_subagent_takeaway_backup --> agent_subagent
    agent_subagent_takeaway_backup -.-> agent_utils
    agent_subagent_takeaway_backup -.-> agent_task_scheduler
    agent_subagent_takeaway_backup -.-> agent_task_scheduler
    agent_subagent_takeaway_build --> agent_subagent
    agent_subagent_takeaway_build -.-> agent_utils
    agent_subagent_takeaway_catalog -.-> agent_utils
    agent_subagent_task_board -.-> agent_jsonl_history
    agent_subagent_templates -.-> agent_lines
    agent_subagent_templates --> agent_subagent_role_templates
    agent_subagent_templates -.-> agent_audit_facade
    agent_subagent_templates -.-> agent_audit_facade
    agent_subagent_tool_loop -.-> agent_tools
    agent_subagent_tool_loop --> agent_subagent_readonly_policy
    agent_subagent_toolset -.-> agent_security_actor_matrix
    agent_subagent_toolset --> agent_subagent_readonly_policy
    agent_subagent_toolset --> agent_subagent_operation_rules
    agent_subagent_toolset -.-> agent_guardrails
    agent_subagent_toolset --> agent_subagent_sandbox
    agent_system_prompt_config --> agent_logging_utils
    agent_system_prompt_config -.-> agent_utils_singleton_manager
    agent_system_prompt_manager --> agent_system_prompt_config
    agent_system_tools -.-> agent_tools_file_tools
    agent_system_tools -.-> agent_tools_workspace_tools
    agent_system_tools -.-> agent_tools_browser_tools
    agent_system_tools -.-> agent_tools_process_tools
    agent_system_tools -.-> agent_tools_task_tools
    agent_system_tools -.-> agent_tools_shell_tools
    agent_system_tools -.-> agent_utils
    agent_system_tools -.-> agent_memory_topic_policy
    agent_task_planner_dag -.-> agent_logging_utils
    agent_task_planner_enhanced_dag -.-> agent_logging_utils
    agent_task_planner_enhanced_dag --> agent_task_planner_dag
    agent_task_planner_enhanced_planner --> agent_task_planner_enhanced_dag
    agent_task_planner_enhanced_planner -.-> agent_logging_utils
    agent_task_planner_observability -.-> agent_logging_utils
    agent_task_planner_observability -.-> agent_monitoring_business_metrics
    agent_task_planner_planner -.-> agent_logging_utils
    agent_task_scheduler --> agent_logging_utils
    agent_task_scheduler -.-> agent_utils
    agent_task_scheduler -.-> agent_utils_singleton_manager
    agent_task_scheduler -.-> agent_observability_acr
    agent_task_scheduler --> agent_permission_system
    agent_task_scheduler --> agent_tool_gate
    agent_task_scheduler --> agent_tool_gate
    agent_task_scheduler --> agent_tool_gate
    agent_task_scheduler --> agent_tool_gate
    agent_task_scheduler --> agent_llm_idle_gate
    agent_task_scheduler --> agent_llm_idle_gate
    agent_task_scheduler -.-> agent_maintenance_zero_token_jobs
    agent_task_scheduler --> agent_weekly_report_generator
    agent_task_scheduler --> agent_schedule_rrule
    agent_task_scheduler -.-> agent_extensions_channel_bridge
    agent_task_scheduler --> agent_llm_idle_gate
    agent_task_scheduler -.-> agent_monitoring_observability_config
    agent_task_scheduler -.-> agent_monitoring_observability_config
    agent_task_scheduler -.-> agent_monitoring_observability_config
    agent_task_scheduler --> agent_schedule_rrule
    agent_task_scheduler -.-> agent_monitoring_observability_config
    agent_task_scheduler -.-> agent_monitoring_observability_config
    agent_task_scheduler -.-> agent_monitoring_observability_config
    agent_tasks_hooks -.-> agent_audit_facade
    agent_tasks_hooks -.-> agent_observability_trace_v2
    agent_tasks_hooks -.-> agent_observability_trace_v2
    agent_tasks_service -.-> agent_audit_facade
    agent_tasks_service -.-> agent_session_inbox
    agent_test_permission_system --> agent_permission_system
    agent_text_tools --> agent_logging_utils
    agent_tool_approval -.-> agent_skills_mgmt_approval
    agent_tool_approval -.-> agent_utils_cross_process_lock
    agent_tool_approval -.-> agent_skills_mgmt_approval
    agent_tool_approval -.-> agent_lines_models
    agent_tool_calling --> agent_logging_utils
    agent_tool_calling --> agent
    agent_tool_calling --> agent_rate_limiter
    agent_tool_calling --> agent_circuit_breaker
    agent_tool_calling --> agent
    agent_tool_calling -.-> agent_descriptors_bridge
    agent_tool_calling --> agent_llm_idle_gate
    agent_tool_calling -.-> agent_capregistry_identity
    agent_tool_calling --> agent_response_workflows
    agent_tool_calling -.-> agent_capregistry_identity
    agent_tool_calling -.-> agent_observability_events
    agent_tool_calling --> agent_llm_idle_gate
    agent_tool_calling -.-> agent_tasks
    agent_tool_calling --> agent_timeout_budget
    agent_tool_calling --> agent_timeout_budget
    agent_tool_calling --> agent_tools_prompt_guard
    agent_tool_calling -.-> agent_monitoring_business_metrics
    agent_tool_calling -.-> agent_skills_mgmt
    agent_tool_calling -.-> agent_observability_trace_v2
    agent_tool_calling -.-> agent_observability_tool_trace
    agent_tool_calling --> agent_response_workflows
    agent_tool_calling -.-> agent_tasks
    agent_tool_calling --> agent_llm_idle_gate
    agent_tool_calling --> agent_timeout_budget
    agent_tool_calling --> agent_timeout_budget
    agent_tool_calling -.-> agent_tasks
    agent_tool_calling -.-> agent_tasks
    agent_tool_calling -.-> agent_tasks
    agent_tool_calling -.-> agent_tasks
    agent_tool_calling --> agent_timeout_budget
    agent_tool_calling --> agent_timeout_budget
    agent_tool_exemptions -.-> agent_lines
    agent_tool_exemptions --> agent
    agent_tool_exemptions --> agent
    agent_tool_exemptions -.-> agent_settings_service
    agent_tool_exemptions -.-> agent_settings_resolver
    agent_tool_fewshot_store -.-> agent_utils_sensitive_data_filter
    agent_tool_gate --> agent_permission_system
    agent_tool_gate -.-> agent_subagent_sandbox
    agent_tool_gate -.-> agent_monitoring
    agent_tool_gate -.-> agent_observability_trace_v2
    agent_tool_gate --> agent_tool_approval
    agent_tool_gate --> agent_approval_surface
    agent_tool_gate -.-> agent_audit_facade
    agent_tool_gate -.-> agent_audit_facade
    agent_tool_gate -.-> agent_settings_overrides
    agent_tool_gate -.-> agent_settings_resolver
    agent_tool_gate -.-> agent_audit_chain
    agent_tool_gate -.-> agent_audit_facade
    agent_tool_gate -.-> agent_audit_chain
    agent_tool_gate -.-> agent_audit_facade
    agent_tool_gate -.-> agent_lines_models
    agent_tool_gate --> agent
    agent_tool_gate -.-> agent_human_in_the_loop_hitl
    agent_tool_gate -.-> agent_human_in_the_loop_ethics
    agent_tool_gate --> agent_permission_system
    agent_tool_gate -.-> agent_settings_overrides
    agent_tool_gate --> agent_permission_system
    agent_tool_gate -.-> agent_lines
    agent_tool_hooks -.-> agent_utils
    agent_tool_hooks -.-> agent_audit_facade
    agent_tool_hooks -.-> agent_audit_facade
    agent_tool_router -.-> agent_observability_tool_trace
    agent_tool_router -.-> agent_observability_tool_trace
    agent_tool_router -.-> agent_evolution_injector
    agent_tool_router -.-> agent_monitoring_tracing
    agent_tool_router_hybrid --> agent_logging_utils
    agent_tool_router_hybrid -.-> agent_utils
    agent_tool_router_hybrid -.-> agent_observability_tool_trace
    agent_tool_router_hybrid --> agent_tool_router
    agent_tool_router_hybrid -.-> agent_monitoring_prometheus
    agent_tool_router_hybrid -.-> agent_orchestrator_routing_observability
    agent_tool_router_reranker --> agent_logging_utils
    agent_tool_router_reranker -.-> agent_utils
    agent_tool_router_reranker -.-> agent_utils_singleton_manager
    agent_tool_schema_pruner -.-> agent_capregistry
    agent_tools -.-> agent_rate_limiter
    agent_tools --> agent_tools_persistence
    agent_tools --> agent_tools_persistence
    agent_tools --> agent_tools_persistence
    agent_tools -.-> agent_guardrails_injection_defense
    agent_tools -.-> agent_guardrails_untrusted_ingest
    agent_tools -.-> agent_lines
    agent_tools -.-> agent_logging_utils
    agent_tools -.-> agent_audit_chain
    agent_tools -.-> agent_audit_facade
    agent_tools -.-> agent_lines_models
    agent_tools -.-> agent_self_healing_saga
    agent_tools -.-> agent_inbound_readonly_guard
    agent_tools -.-> agent_tool_gate
    agent_tools -.-> agent_tasks
    agent_tools -.-> agent_lines_models
    agent_tools -.-> agent_lines
    agent_tools -.-> agent_lines_callability
    agent_tools -.-> agent_descriptors_registry
    agent_tools -.-> agent_lines_callability
    agent_tools -.-> agent_timeout_budget
    agent_tools --> agent_tools_governance
    agent_tools -.-> agent_context_checkpoint
    agent_tools -.-> agent_context_image_offload
    agent_tools -.-> agent_context_spill
    agent_tools -.-> agent_tool_hooks
    agent_tools -.-> agent_context_tool_result_pruner
    agent_tools -.-> agent_tool_hooks
    agent_tools_ask_tools --> agent_tools
    agent_tools_ask_tools -.-> agent_context
    agent_tools_ask_tools -.-> agent_context
    agent_tools_browser_tools -.-> agent_guardrails_ssrf_guard
    agent_tools_browser_tools -.-> agent_guardrails_ssrf_guard
    agent_tools_browser_tools -.-> agent_guardrails_ssrf_guard
    agent_tools_code_tools --> agent
    agent_tools_code_tools -.-> agent_diagram_tools
    agent_tools_code_tools -.-> agent_text_tools
    agent_tools_code_tools -.-> agent_data_process_tools
    agent_tools_code_tools -.-> agent_async_executor
    agent_tools_code_tools -.-> agent_code_review
    agent_tools_code_tools -.-> agent_scheduling
    agent_tools_code_tools -.-> agent_scheduling
    agent_tools_code_tools -.-> agent_scheduling
    agent_tools_code_tools -.-> agent_scheduling
    agent_tools_code_tools -.-> agent_scheduling
    agent_tools_code_tools -.-> agent_scheduling
    agent_tools_code_tools -.-> agent_scheduling
    agent_tools_code_tools -.-> agent_tool_gate
    agent_tools_code_tools -.-> agent_tool_gate
    agent_tools_collab_tools --> agent_tools
    agent_tools_collab_tools -.-> agent_collab
    agent_tools_core_tools --> agent
    agent_tools_core_tools -.-> agent_system_tools
    agent_tools_core_tools -.-> agent_memory_topic_policy
    agent_tools_db_tools --> agent
    agent_tools_discovery_service -.-> agent_extensions_base
    agent_tools_discovery_service --> agent_tools_mcp_connector
    agent_tools_discovery_service -.-> agent_tool_gate
    agent_tools_discovery_service -.-> agent_extensions_market
    agent_tools_docx_tools --> agent
    agent_tools_docx_tools -.-> agent_office_docx_text
    agent_tools_docx_tools -.-> agent_system_tools
    agent_tools_ext_tools --> agent
    agent_tools_ext_tools -.-> agent_extensions_market
    agent_tools_ext_tools --> agent_tools_tool_generator
    agent_tools_extra_tools --> agent
    agent_tools_extra_tools -.-> agent_system_tools
    agent_tools_extra_tools -.-> agent_system_tools
    agent_tools_extra_tools -.-> agent_system_tools
    agent_tools_extra_tools --> agent_tools_browser_tools
    agent_tools_extra_tools --> agent_tools_browser_tools
    agent_tools_extra_tools --> agent_tools_browser_tools
    agent_tools_extra_tools --> agent_tools_browser_tools
    agent_tools_extra_tools --> agent_tools_workspace_tools
    agent_tools_extra_tools --> agent_tools_workspace_tools
    agent_tools_extra_tools --> agent_tools_workspace_tools
    agent_tools_extra_tools --> agent_tools_workspace_tools
    agent_tools_extra_tools -.-> agent_pdf_tools
    agent_tools_extra_tools -.-> agent_weekly_report_generator
    agent_tools_fan_out_tools --> agent
    agent_tools_fan_out_tools -.-> agent_subagent_executor
    agent_tools_fan_out_tools -.-> agent_subagent_executor
    agent_tools_fan_out_tools -.-> agent_subagent_delegation
    agent_tools_fan_out_tools --> agent_tools_subagent_tools
    agent_tools_fan_out_tools -.-> agent_subagent_delegation
    agent_tools_fan_out_tools -.-> agent_subagent_delegation
    agent_tools_fan_out_tools -.-> agent_subagent_toolset
    agent_tools_fan_out_tools --> agent_tools_subagent_tools
    agent_tools_fan_out_tools -.-> agent_subagent_channel
    agent_tools_fan_out_tools -.-> agent_lines
    agent_tools_fan_out_tools -.-> agent_subagent_assembly
    agent_tools_fan_out_tools -.-> agent_subagent_container
    agent_tools_fan_out_tools -.-> agent_subagent_lifecycle
    agent_tools_fan_out_tools -.-> agent_lines
    agent_tools_fan_out_tools -.-> agent_observability_trace_v2
    agent_tools_fan_out_tools -.-> agent_subagent_local_inference
    agent_tools_fan_out_tools -.-> agent_monitoring_tracing
    agent_tools_fan_out_tools -.-> agent_subagent_barrier
    agent_tools_fan_out_tools -.-> agent_subagent_executor
    agent_tools_fan_out_tools -.-> agent_subagent_lifecycle
    agent_tools_fan_out_tools -.-> agent_subagent_rounds
    agent_tools_file_tools -.-> agent_logging_utils
    agent_tools_file_tools -.-> agent_sandbox_fs_fence
    agent_tools_file_tools_reg --> agent
    agent_tools_file_tools_reg --> agent_tools_search_tools
    agent_tools_file_tools_reg -.-> agent_system_tools
    agent_tools_file_tools_reg -.-> agent_compression_tools
    agent_tools_file_tools_reg -.-> agent_diff_tools
    agent_tools_file_tools_reg -.-> agent_policy_taint
    agent_tools_file_tools_reg -.-> agent_context_spill
    agent_tools_file_tools_reg -.-> agent_subagent_readonly_policy
    agent_tools_file_tools_reg --> agent_tools_file_tools
    agent_tools_git_tools --> agent
    agent_tools_git_tools -.-> agent_utils
    agent_tools_goal_tools --> agent_tools
    agent_tools_goal_tools -.-> agent_context
    agent_tools_governance -.-> agent_audit_facade
    agent_tools_image_read_tools --> agent
    agent_tools_image_read_tools -.-> agent_context_image_offload
    agent_tools_image_read_tools -.-> agent_context_image_offload
    agent_tools_lint_tools --> agent
    agent_tools_lint_tools -.-> agent_utils
    agent_tools_mcp_connector --> agent
    agent_tools_mcp_connector -.-> agent_guardrails
    agent_tools_mcp_connector -.-> agent_tool_router
    agent_tools_mcp_resource_tools --> agent
    agent_tools_mcp_resource_tools --> agent_tools_mcp_connector
    agent_tools_mcp_resource_tools -.-> agent_audit_facade
    agent_tools_notify_tools --> agent
    agent_tools_observability -.-> agent_logging_utils
    agent_tools_observability -.-> agent_monitoring_business_metrics
    agent_tools_office_write_tools --> agent
    agent_tools_office_write_tools -.-> agent_office_writers
    agent_tools_office_write_tools -.-> agent_office_writers
    agent_tools_office_write_tools -.-> agent_office_writers
    agent_tools_orchestration_tools --> agent
    agent_tools_orchestration_tools -.-> agent_orchestration
    agent_tools_orchestration_tools -.-> agent_context
    agent_tools_orchestration_tools -.-> agent_async_executor
    agent_tools_orchestration_tools -.-> agent_tool_gate
    agent_tools_orchestration_tools -.-> agent_tool_gate
    agent_tools_pdf_tools --> agent
    agent_tools_pdf_tools -.-> agent_logging_utils
    agent_tools_pdf_tools -.-> agent_pdf_tools
    agent_tools_persistence -.-> agent_safe_paths
    agent_tools_persistence --> agent_tools_tool_generator
    agent_tools_persistence --> agent
    agent_tools_persistence --> agent
    agent_tools_plan_mode_tools --> agent
    agent_tools_plan_mode_tools -.-> agent_context
    agent_tools_plan_tools --> agent
    agent_tools_plan_tools -.-> agent_observability_trace_v2
    agent_tools_pptx_tools --> agent
    agent_tools_pptx_tools -.-> agent_office_pptx_text
    agent_tools_pptx_tools -.-> agent_system_tools
    agent_tools_process_tools -.-> agent_sandbox
    agent_tools_process_tools -.-> agent_sandbox_win_acl
    agent_tools_schedule_tools --> agent
    agent_tools_schedule_tools -.-> agent_context
    agent_tools_schedule_tools -.-> agent_audit_facade
    agent_tools_schedule_tools -.-> agent_task_scheduler
    agent_tools_schedule_tools -.-> agent_agent_prompt_tasks
    agent_tools_schedule_tools -.-> agent_agent_prompt_tasks
    agent_tools_schedule_tools -.-> agent_agent_prompt_tasks
    agent_tools_schedule_tools -.-> agent_agent_prompt_tasks
    agent_tools_schedule_tools -.-> agent_agent_prompt_tasks
    agent_tools_search_tools --> agent
    agent_tools_search_tools -.-> agent_sandbox_fs_fence
    agent_tools_search_tools --> agent_tools_file_tools
    agent_tools_session_message_tools --> agent
    agent_tools_session_message_tools --> agent
    agent_tools_session_message_tools -.-> agent_context
    agent_tools_session_message_tools -.-> agent_audit_facade
    agent_tools_session_tools --> agent_tools
    agent_tools_session_tools -.-> agent_context
    agent_tools_session_tools -.-> agent_context
    agent_tools_session_tools -.-> agent_context
    agent_tools_shell_tools -.-> agent_subagent_sandbox
    agent_tools_shell_tools -.-> agent_sandbox
    agent_tools_shell_tools -.-> agent_sandbox_win_acl
    agent_tools_shell_tools -.-> agent_sandbox
    agent_tools_shell_tools -.-> agent_context_spill
    agent_tools_shell_tools -.-> agent_audit_facade
    agent_tools_shell_tools -.-> agent_sandbox
    agent_tools_shell_tools -.-> agent_subagent_sandbox
    agent_tools_skill_node_tools --> agent
    agent_tools_skill_node_tools -.-> agent_skills_mgmt
    agent_tools_skill_node_tools -.-> agent_state_manager
    agent_tools_skill_tools --> agent
    agent_tools_skill_tools -.-> agent_state_manager
    agent_tools_software_tools --> agent
    agent_tools_software_tools -.-> agent_utils
    agent_tools_software_tools -.-> agent_audit_facade
    agent_tools_subagent_control --> agent_tools
    agent_tools_subagent_control -.-> agent_subagent_runs
    agent_tools_subagent_control -.-> agent_subagent_runs
    agent_tools_subagent_control -.-> agent_subagent_runs
    agent_tools_subagent_control -.-> agent_subagent_runs
    agent_tools_subagent_control -.-> agent_subagent_runs
    agent_tools_subagent_control -.-> agent_subagent_runs
    agent_tools_subagent_control -.-> agent_subagent_resume
    agent_tools_subagent_control -.-> agent_subagent_llm_factory
    agent_tools_subagent_control -.-> agent_subagent_llm_factory
    agent_tools_subagent_tools --> agent
    agent_tools_subagent_tools -.-> agent_subagent_default_tools
    agent_tools_subagent_tools -.-> agent_subagent_delegation
    agent_tools_subagent_tools -.-> agent_subagent_delegation
    agent_tools_subagent_tools -.-> agent_subagent_container
    agent_tools_subagent_tools -.-> agent_subagent_channel
    agent_tools_subagent_tools -.-> agent_subagent_readonly_policy
    agent_tools_subagent_tools -.-> agent_audit_facade
    agent_tools_subagent_tools --> agent_tools_goal_tools
    agent_tools_subagent_tools -.-> agent_subagent_fork_context
    agent_tools_subagent_tools -.-> agent_monitoring_tracing
    agent_tools_subagent_tools -.-> agent_subagent_runs
    agent_tools_subagent_tools -.-> agent_subagent_local_inference
    agent_tools_subagent_tools -.-> agent_subagent_role_templates
    agent_tools_subagent_tools -.-> agent_subagent_llm_factory
    agent_tools_subagent_tools -.-> agent_subagent_llm_factory
    agent_tools_subagent_tools -.-> agent_subagent_llm_factory
    agent_tools_subagent_tools -.-> agent_subagent_llm_factory
    agent_tools_system_tools --> agent
    agent_tools_system_tools --> agent_tools_shell_tools
    agent_tools_system_tools -.-> agent_system_tools
    agent_tools_system_tools -.-> agent_system_tools
    agent_tools_system_tools -.-> agent_async_executor
    agent_tools_system_tools -.-> agent_tool_gate
    agent_tools_system_tools -.-> agent_tool_gate
    agent_tools_task_tools -.-> agent_observability_escape
    agent_tools_task_tools -.-> agent_observability_escape
    agent_tools_task_tools -.-> agent_task_scheduler
    agent_tools_task_tools -.-> agent_agent_prompt_tasks
    agent_tools_task_tools -.-> agent_agent_prompt_tasks
    agent_tools_task_tools -.-> agent_task_scheduler
    agent_tools_task_tools -.-> agent_task_scheduler
    agent_tools_team_task_tools --> agent
    agent_tools_team_task_tools -.-> agent_subagent_task_board
    agent_tools_team_task_tools -.-> agent_context
    agent_tools_terminal_tools --> agent
    agent_tools_terminal_tools --> agent
    agent_tools_test_tools --> agent
    agent_tools_test_tools -.-> agent_utils
    agent_tools_test_tools -.-> agent_sandbox_fs_fence
    agent_tools_tool_generator --> agent
    agent_tools_tool_generator -.-> agent_logging_utils
    agent_tools_tool_generator -.-> agent_utils
    agent_tools_translate_research_tools --> agent
    agent_tools_translate_research_tools -.-> agent_context
    agent_tools_ui_guard_tools --> agent
    agent_tools_ui_guard_tools -.-> agent_ui_guard
    agent_tools_ui_guard_tools -.-> agent_ui_guard
    agent_tools_web_tools --> agent
    agent_tools_web_tools -.-> agent_web
    agent_tools_web_tools -.-> agent_network_config
    agent_tools_web_tools -.-> agent_search_aggregator
    agent_tools_win_bash -.-> agent_utils
    agent_tools_workspace_env_tools --> agent
    agent_tools_workspace_env_tools -.-> agent_context
    agent_tools_workspace_env_tools -.-> agent_skills_mgmt
    agent_tools_workspace_tools -.-> agent_sandbox_fs_fence
    agent_tools_workspace_tools -.-> agent_sandbox_fs_fence
    agent_tools_worktree_tools --> agent
    agent_tools_worktree_tools --> agent
    agent_tools_xlsx_tools --> agent
    agent_tools_xlsx_tools -.-> agent_office_xlsx_text
    agent_tools_xlsx_tools -.-> agent_system_tools
    agent_tools_prompt_guard --> agent
    agent_tools_prompt_guard -.-> agent_lines
    agent_ui_guard --> agent_ui_guard_models
    agent_ui_guard --> agent_ui_guard_engine
    agent_ui_guard --> agent_ui_guard_fixer
    agent_ui_guard_engine --> agent_ui_guard_models
    agent_ui_guard_engine -.-> agent_utils
    agent_ui_guard_fixer --> agent_ui_guard_engine
    agent_ui_panels_data --> agent_ui_panels_schema
    agent_ui_panels_data -.-> agent_safe_paths
    agent_ui_panels_data -.-> agent_safe_paths
    agent_ui_panels_data -.-> agent_safe_paths
    agent_ui_panels_data -.-> agent_approval_surface
    agent_ui_panels_data -.-> agent_security
    agent_ui_panels_data -.-> agent_observability_events
    agent_ui_panels_data -.-> agent_digestion_shadow
    agent_ui_panels_data -.-> agent_digestion_internalize
    agent_ui_panels_data -.-> agent_digestion_shadow
    agent_ui_panels_data -.-> agent_security_alerts
    agent_ui_panels_data -.-> agent_observability_events
    agent_ui_panels_data -.-> agent_monitoring_cost_brake
    agent_ui_panels_data -.-> agent_observability_utc
    agent_ui_panels_data -.-> agent_monitoring_cost_brake
    agent_ui_panels_data -.-> agent_observability_acr
    agent_ui_panels_data -.-> agent_observability_acr
    agent_ui_panels_data -.-> agent_observability_utc
    agent_ui_panels_data -.-> agent_observability_model_degrade
    agent_ui_panels_data -.-> agent_observability_escape
    agent_ui_panels_data -.-> agent_self_healing_levels
    agent_ui_panels_data -.-> agent_observability_events
    agent_ui_panels_data -.-> agent_disaster_recovery
    agent_ui_panels_data -.-> agent_memory_taxonomy
    agent_ui_panels_data -.-> agent_memory_layered_store
    agent_ui_panels_data -.-> agent_guardrails_safe_render
    agent_ui_panels_data -.-> agent_guardrails_boundary_words
    agent_ui_panels_data -.-> agent_guardrails_injection_defense
    agent_ui_panels_data -.-> agent_descriptors_registry
    agent_ui_panels_data -.-> agent_descriptors_registry
    agent_ui_panels_data -.-> agent_server_routes_routes_approval
    agent_ui_panels_data -.-> agent_security_governance_bridge
    agent_ui_panels_data -.-> agent_eval_metrics
    agent_ui_panels_data -.-> agent_audit_chain
    agent_ui_panels_schema -.-> agent_monitoring_cost_brake
    agent_utils_cross_process_lock --> agent_utils_obs_hooks
    agent_utils_cross_process_lock -.-> agent_monitoring_metrics
    agent_utils_cross_process_lock -.-> agent_audit
    agent_utils_observability -.-> agent_logging_utils
    agent_utils_observability -.-> agent_monitoring_business_metrics
    agent_utils_perf_monitor -.-> agent_logging_utils
    agent_utils_perf_monitor -.-> agent_logging_utils
    agent_utils_perf_monitor -.-> agent_logging_utils
    agent_utils_perf_monitor -.-> agent_logging_utils
    agent_utils_sensitive_data_filter --> agent_utils_singleton_manager
    agent_utils_token_redactor -.-> agent_logging_utils
    agent_v2_performance_patch --> agent_logging_utils
    agent_verification_output_validator -.-> agent_monitoring_metrics
    agent_verification_output_validator -.-> agent_guardrails_output_guard
    agent_web_browser_agent -.-> agent_error_handler
    agent_web_browser_agent -.-> agent_error_handler
    agent_web_browser_agent -.-> agent_error_handler
    agent_web_http_client -.-> agent_guardrails_ssrf_guard
    agent_web_http_client -.-> agent_monitoring_observability_config
    agent_web_http_client -.-> agent_monitoring_observability_config
    agent_web_http_client -.-> agent_guardrails_egress_guard
    agent_web_http_client -.-> agent_guardrails
    agent_web_http_client -.-> agent_monitoring_observability_config
    agent_web_http_client -.-> agent_monitoring_observability_config
    agent_web_http_client -.-> agent_guardrails
    agent_web_observability -.-> agent_logging_utils
    agent_web_observability -.-> agent_monitoring_business_metrics
    agent_web_search -.-> agent_logging_utils
    agent_weekly_report_generator --> agent_logging_utils
    agent_weekly_report_generator --> agent_data_analytics
    agent_workflow_engine_matcher -.-> agent_logging_utils
    agent_workflow_engine_observability -.-> agent_logging_utils
    agent_workflow_engine_observability -.-> agent_monitoring_business_metrics
    agent_workflow_engine_registry -.-> agent_logging_utils
    agent_workflow_learning_compiler -.-> agent_llm_monitor
    agent_workflow_learning_compiler -.-> agent_lines_models
    agent_workflow_learning_compiler -.-> agent_lines_models
    agent_workflow_learning_compiler -.-> agent_context_session_title
    agent_workflow_learning_executor -.-> agent_observability_tool_trace
    agent_workflow_learning_governance -.-> agent_lines_models
    agent_workflow_learning_matcher -.-> agent_logging_utils
    agent_workflow_learning_observability -.-> agent_monitoring_business_metrics
    agent_workflow_learning_retrieval -.-> agent_knowledge_search
    agent_workflow_learning_service -.-> agent_state_manager
    agent_workflow_learning_service -.-> agent_skills_mgmt_service
    agent_workflow_learning_service -.-> agent_skills_mgmt_assessor
    agent_workflow_learning_skill_converter -.-> agent_logging_utils
    agent_workflow_learning_validator -.-> agent_lines_models
    agent_workflow_learning_validator -.-> agent_response_workflows
```

## 图例说明
- `-->` : 普通依赖（灰色实线）
- `-.->` : 跨层调用（允许但需关注，黄色虚线）
- `==>|违规|` : 跨层违规调用（红色粗线，目标节点红色背景，需修复）

## 统计信息
- 扫描文件数: 934
- 模块节点数: 800
- 依赖边数: 2800
- 跨层调用数: 1797
- 违规调用数: 0
- 动态 import 数: 1
