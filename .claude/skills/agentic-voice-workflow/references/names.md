# Names the voice agent skill relies on

The skill's guard test reads this list. Each name must be defined in its file, and each value must be a string in it.

| File | Names | Values |
|---|---|---|
| `src/cosa/agents/agentic_job_base.py` | `AgenticJobBase`, `JOB_TYPE`, `JOB_PREFIX`, `last_question_asked`, `do_all`, `_execute`, `_run_execute`, `_cancel_requested`, `base_id`, `interactive`, `id_hash`, `artifacts`, `_io_view_link`, `cost_summary`, `_set_chain_identity`, `reattached` |  |
| `src/cosa/agents/utils/agent_notification_dispatcher.py` | `make_interface_functions`, `ask_extras`, `feedback_extras`, `notify_progress`, `take_last_ask_answer_source`, `ask_confirmation`, `ask_confirmation_answer`, `source` | `human`, `default`, `not_operator`, `unattributed` |
| `src/cosa/agents/demo_builder/cosa_interface.py` | `_get_sender_id`, `edit_texts` |  |
| `src/cosa/agents/demo_builder/job.py` | `_check_answered_by_operator` |  |
| `src/cosa/agents/podcast_generator/job.py` | `PodcastGeneratorJob` |  |
| `src/cosa/agents/test_fix_expediter/state.py` | `VoiceGateTimeoutError`, `VoiceGateUnreachableError` |  |
| `src/cosa/agents/shared/config_loader.py` | `load_dataclass_from_ini` |  |
| `src/cosa/agents/shared/bounded_cc_client.py` | `BoundedCCClientBase` |  |
| `src/cosa/utils/model_spec.py` | `resolve_model` |  |
| `src/cosa/agents/runtime_argument_expeditor/agent_registry.py` | `JOB_ARG_CONTRACTS` |  |
| `src/cosa/agents/runtime_argument_expeditor/expeditor.py` | `fallback_questions`, `file_args`, `special_handlers` |  |
| `src/cosa/agents/notification_proxy/config.py` | `TEST_PROFILES` | `all_agents` |
| `src/cosa/agents/test_suite/v2_client.py` | `read_reply` | `waiting` |
| `src/cosa/rest/agentic_job_factory.py` | `_UNWRAPPED_JOB_BUILDERS`, `_finish`, `_resume_checkpoint`, `_require_admin_person`, `reason` |  |
| `src/cosa/rest/auth_middleware.py` | `require_admin` |  |
| `src/cosa/rest/approved_jobs.py` | `JobKind`, `REGISTRY`, `source_argument`, `silence_starts`, `answer_seconds` | `host_run` |
| `src/cosa/rest/job_persistence.py` | `AGENTIC_JOB_TYPES`, `REATTACHABLE_JOB_TYPES`, `mark_interrupted_jobs` |  |
| `src/cosa/rest/routers/v2_ask.py` | `command`, `args`, `scheduled_at`, `monopolize`, `path`, `status`, `error` |  |
| `src/cosa/rest/todo_fifo_queue.py` | `CARD_LABELS` |  |
| `src/cosa/rest/v2/flow.py` | `submit`, `speak` | `needs_input`, `failed` |
| `src/cosa/rest/v2/registry.py` | `_SPEAKABLE_AGENTIC`, `_USER_INITIABLE_AGENTIC`, `_AGENTIC_DESCRIPTIONS` |  |
| `src/cosa/rest/v2/router_prompt_generator.py` | `_SERVED_ORDER` |  |
| `src/cosa/rest/v2/source_document.py` | `resolve_within_root` |  |
| `src/cosa/rest/running_fifo_queue.py` |  | `abstract`, `report_path`, `checkpoint` |
| `src/lupin_mcp/cosa_voice_mcp.py` | `request_job`, `job_request_status` |  |
| `src/tests/helpers/suite_lineage.py` | `lineage_request` |  |
| `src/tests/unit/test_file_arg_card_contract.py` | `PROFILE_FOR_COMMAND` |  |
| `src/tests/unit/test_v2_agents_endpoint.py` | `EXPECTED_COMMANDS` |  |
| `src/tests/unit/test_v2_registry_drift_guard.py` | `INITIAL_DETECTION_EXEMPTIONS` |  |
