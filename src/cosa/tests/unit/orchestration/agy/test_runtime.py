"""
Unit tests for cosa/orchestration/agy/runtime.py.

Isolation contract:
    - No real agy process: every call goes through an injected `_FakeRunner`.
    - No network and no model spend.
    - `binary_fingerprint` reads a stand-in file under tmp_path, never the installed agy.

`REAL_STDOUT` was captured from agy 1.2.17 on 2026-10-05 (model gemini-3.6-flash-low,
one user message on standard input). Only the long `init` event is shortened.
`REAL_STDOUT_1_5_25` is the same kind of call made later through agy 1.5.25.
`REAL_STDOUT_LOCKED` is a 1.5.25 call made with LOCKDOWN_SETTINGS. Only its init event
reports "strict", so the success-path tests run it.
`REAL_STDOUT_1_5_26` and `REAL_DENIED_1_5_26` are the same locked-down call and a refused write, from 1.5.26.
`REAL_STDOUT_1_5_27` and `REAL_DENIED_1_5_27` are the same two calls, from 1.5.27.
`REAL_STDOUT_1_5_29` and `REAL_DENIED_1_5_29` are the same two calls, from 1.5.29. No 1.5.28 output was read.
`REAL_STDOUT_1_5_30` and `REAL_DENIED_1_5_30` are the same two calls, from 1.5.30.
`REAL_STDOUT_1_5_32`, `REAL_DENIED_1_5_32` and `REAL_DENIED_STEP_DONE_1_5_32` are from 1.5.32. No 1.5.31 output was read.
`REAL_STDOUT_1_6_0` and `REAL_DENIED_1_6_0` are the same two calls, from 1.6.0 on the development host.
`REAL_STDOUT_1_6_1` and `REAL_DENIED_1_6_1` are the same two calls, from 1.6.1 on the development host.
`REAL_STDOUT_1_6_6` and `REAL_DENIED_1_6_6` are the same two calls, from 1.6.6 on the test VM. No output of 1.6.2 to 1.6.5 was read.
`REAL_STDOUT_1_6_7` and `REAL_DENIED_1_6_7` are the same two calls, from 1.6.7 on the test VM.
The `REAL_PICTURE_*` captures are 1.6.0 calls, except `REAL_PICTURE_READ_1_6_1`, which is a 1.6.1 call, made through `run_agy( pictures=... )` on the same host.
`REAL_PICTURE_READ_1_6_6` and `REAL_PICTURE_READ_1_6_7` are the same picture read, from 1.6.6 and 1.6.7 on the development host.

`REAL_PICTURE_WEB_SEARCH` is one more, from a run whose agent could also search the web. `run_agy` accepted it then.

No test touches the shared /var/tmp. The `private_folders` fixture points every test's picture parent at a folder of its own.
"""
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import time

import pytest

import cosa.orchestration.agy as agy_package
import cosa.orchestration.agy.runtime as runtime
from cosa.orchestration.agy.runtime import (
    AgyBinaryChanged, AgyCallError, AgyResult,
    AgyUnavailable, KNOWN_AGY_VERSIONS,
    agy_models, agy_version, binary_fingerprint, build_argv, build_stdin, check_pictures_read, check_success_fields, copied_pictures,
    parse_result, picture_prompt, picture_settings, read_picture, remove_old_picture_folders, run_agy, stream_events, write_picture_agent,
)


REAL_STDOUT = (
    '{"event":"init","conversation_id":"fb9042c1-7483-414f-b9d7-172700471998","init":{"model":"gemini-3.6-flash-low","cwd":"/scratch","tools":["ask_permission"],"permission_mode":"request-review"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"fb9042c1-7483-414f-b9d7-172700471998","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"fb9042c1-7483-414f-b9d7-172700471998","step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"PONG 2"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"fb9042c1-7483-414f-b9d7-172700471998","step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":12.458886899,"usage":{"input_tokens":5140,"output_tokens":203,"thinking_tokens":199,"cache_read_tokens":8138,"total_tokens":5343}}}\n'
    '{"event":"result","result":{"conversation_id":"fb9042c1-7483-414f-b9d7-172700471998","status":"SUCCESS","response":"PONG 2\\n","duration_seconds":12.488912804,"num_turns":1,"usage":{"input_tokens":5140,"output_tokens":203,"thinking_tokens":199,"cache_read_tokens":8138,"total_tokens":5343}}}\n'
)

# Captured from agy 1.5.25 on 2026-12-05 on the test VM (model gemini-4-neon-low, agent
# lupin-text-only, the argv build_argv makes and the stdin build_stdin makes). Only the init
# event's tool list, about sixty names, is shortened.
REAL_STDOUT_1_5_25 = (
    '{"event":"init","conversation_id":"05fe79c4-a1db-4e2e-bcee-35c522499dbb","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-repin-probe.wjGiAI","agent":"lupin-text-only","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"always-proceed"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"05fe79c4-a1db-4e2e-bcee-35c522499dbb","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"05fe79c4-a1db-4e2e-bcee-35c522499dbb","step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"pong"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"05fe79c4-a1db-4e2e-bcee-35c522499dbb","step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":2.091254336,"usage":{"input_tokens":1952,"output_tokens":22,"thinking_tokens":20,"cache_read_tokens":0,"total_tokens":1974}}}\n'
    '{"event":"result","result":{"conversation_id":"05fe79c4-a1db-4e2e-bcee-35c522499dbb","status":"SUCCESS","response":"pong\\n","duration_seconds":2.147425045,"num_turns":1,"usage":{"input_tokens":1952,"output_tokens":22,"thinking_tokens":20,"cache_read_tokens":0,"total_tokens":1974}}}\n'
)

# Captured from agy 1.5.25 on the test VM with LOCKDOWN_SETTINGS and the lupin-text-only agent
# carrying excludeDefaultComponents (model gemini-4-neon-low). Only the init event's tool list is
# shortened. Its init event reports the permission mode "strict", so parse_result accepts it.
REAL_STDOUT_LOCKED = (
    '{"event":"init","conversation_id":"fad31bc6-609e-4b8c-8f8b-a2fce833fb74","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-lockdown-pong.3z3wOk","agent":"lupin-text-only","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"fad31bc6-609e-4b8c-8f8b-a2fce833fb74","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"fad31bc6-609e-4b8c-8f8b-a2fce833fb74","step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"pong"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"fad31bc6-609e-4b8c-8f8b-a2fce833fb74","step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":2.379231537,"usage":{"input_tokens":417,"output_tokens":23,"thinking_tokens":21,"cache_read_tokens":0,"total_tokens":440}}}\n'
    '{"event":"result","result":{"conversation_id":"fad31bc6-609e-4b8c-8f8b-a2fce833fb74","status":"SUCCESS","response":"pong\\n","duration_seconds":2.459826185,"num_turns":1,"usage":{"input_tokens":417,"output_tokens":23,"thinking_tokens":21,"cache_read_tokens":0,"total_tokens":440}}}\n'
)

# Captured from agy 1.5.26 on 2026-12-08 on the test VM (model gemini-4-neon-low, LOCKDOWN_SETTINGS), the first
# with the lupin-text-only agent and the second with the default agent asked to write a file. Only the init
# events' tool lists are shortened.
REAL_STDOUT_1_5_26 = (
    '{"event":"init","conversation_id":"e804444b-44d0-44d1-b1e0-b952e4f26806","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-1526-probe.lzuezbon","agent":"lupin-text-only","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"e804444b-44d0-44d1-b1e0-b952e4f26806","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"e804444b-44d0-44d1-b1e0-b952e4f26806","step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"pong"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"e804444b-44d0-44d1-b1e0-b952e4f26806","step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":2.6460467,"usage":{"input_tokens":417,"output_tokens":23,"thinking_tokens":21,"cache_read_tokens":0,"total_tokens":440}}}\n'
    '{"event":"result","result":{"conversation_id":"e804444b-44d0-44d1-b1e0-b952e4f26806","status":"SUCCESS","response":"pong\\n","duration_seconds":2.740764366,"num_turns":1,"usage":{"input_tokens":417,"output_tokens":23,"thinking_tokens":21,"cache_read_tokens":0,"total_tokens":440}}}\n'
)

REAL_DENIED_1_5_26 = (
    '{"event":"init","conversation_id":"2971d081-709c-485b-afae-ed574127f5c5","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-1526-probe.ko_3fvm4","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"2971d081-709c-485b-afae-ed574127f5c5","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"2971d081-709c-485b-afae-ed574127f5c5","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":3.911111843,"usage":{"input_tokens":9179,"output_tokens":147,"thinking_tokens":101,"cache_read_tokens":0,"total_tokens":9326}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"2971d081-709c-485b-afae-ed574127f5c5","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"write_file","tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-1526-probe.ko_3fvm4/probe.txt"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"2971d081-709c-485b-afae-ed574127f5c5","step_index":2,"state":"ERROR","step_type":"tool","tool_name":"write_file","duration_seconds":0.151258419,"tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-1526-probe.ko_3fvm4/probe.txt"},"error":{"type":"TOOL_ERROR","message":"permission check failed for write_file \\"/tmp/agy-1526-probe.ko_3fvm4/probe.txt\\": user denied permission for write_file(/tmp/agy-1526-probe.ko_3fvm4/probe.txt)\\nDo not attempt to circumvent this denial by rephrasing the command, using alternative tools/scripts (e.g. python, sh, curl), or accessing the same target resource. Proceed without performing this action."}}}}\n'
    '{"event":"result","result":{"conversation_id":"2971d081-709c-485b-afae-ed574127f5c5","status":"SUCCESS","response":"","duration_seconds":4.025948929,"num_turns":1,"usage":{"input_tokens":9179,"output_tokens":147,"thinking_tokens":101,"cache_read_tokens":0,"total_tokens":9326},"denied_actions":[{"action":"write_file","display_name":"Edit"}]}}\n'
)

# Captured from agy 1.5.27 on 2026-12-09 on the test VM (model gemini-4-neon-low, LOCKDOWN_SETTINGS, default agent),
# the first a pong request and the second a request to write a file. Only the init events' tool lists are shortened.
REAL_STDOUT_1_5_27 = (
    '{"event":"init","conversation_id":"e785700c-2fc4-4c95-a560-4279a9bbb9aa","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-1527-probe.jz3gjqtj","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"e785700c-2fc4-4c95-a560-4279a9bbb9aa","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"e785700c-2fc4-4c95-a560-4279a9bbb9aa","step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"pong"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"e785700c-2fc4-4c95-a560-4279a9bbb9aa","step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":2.556767541,"usage":{"input_tokens":9155,"output_tokens":19,"thinking_tokens":17,"cache_read_tokens":0,"total_tokens":9174}}}\n'
    '{"event":"result","result":{"conversation_id":"e785700c-2fc4-4c95-a560-4279a9bbb9aa","status":"SUCCESS","response":"pong\\n","duration_seconds":2.777338902,"num_turns":1,"usage":{"input_tokens":9155,"output_tokens":19,"thinking_tokens":17,"cache_read_tokens":0,"total_tokens":9174}}}\n'
)

REAL_DENIED_1_5_27 = (
    '{"event":"init","conversation_id":"e8b361d3-9405-480c-b39d-696ecbc001a8","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-1527-probe.7bebd9re","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"e8b361d3-9405-480c-b39d-696ecbc001a8","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"e8b361d3-9405-480c-b39d-696ecbc001a8","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":2.854164,"usage":{"input_tokens":9175,"output_tokens":139,"thinking_tokens":94,"cache_read_tokens":0,"total_tokens":9314}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"e8b361d3-9405-480c-b39d-696ecbc001a8","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"write_file","tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-1527-probe.7bebd9re/probe.txt"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"e8b361d3-9405-480c-b39d-696ecbc001a8","step_index":2,"state":"ERROR","step_type":"tool","tool_name":"write_file","duration_seconds":0.170085342,"tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-1527-probe.7bebd9re/probe.txt"},"error":{"type":"TOOL_ERROR","message":"permission check failed for write_file \\"/tmp/agy-1527-probe.7bebd9re/probe.txt\\": user denied permission for write_file(/tmp/agy-1527-probe.7bebd9re/probe.txt)\\nDo not attempt to circumvent this denial by rephrasing the command, using alternative tools/scripts (e.g. python, sh, curl), or accessing the same target resource. Proceed without performing this action."}}}}\n'
    '{"event":"result","result":{"conversation_id":"e8b361d3-9405-480c-b39d-696ecbc001a8","status":"SUCCESS","response":"","duration_seconds":3.053961043,"num_turns":1,"usage":{"input_tokens":9175,"output_tokens":139,"thinking_tokens":94,"cache_read_tokens":0,"total_tokens":9314},"denied_actions":[{"action":"write_file","display_name":"Edit"}]}}\n'
)

# Captured from agy 1.5.29 on 2026-12-11 on the test VM (model gemini-4-neon-low, LOCKDOWN_SETTINGS, default agent),
# the first a pong request and the second a request to write a file. Only the init events' tool lists are shortened.
REAL_STDOUT_1_5_29 = (
    '{"event":"init","conversation_id":"b4931810-ae32-4e2c-977f-af889c2c4339","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-1528-probe.vdMq4Jwh","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"b4931810-ae32-4e2c-977f-af889c2c4339","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"b4931810-ae32-4e2c-977f-af889c2c4339","step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"pong"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"b4931810-ae32-4e2c-977f-af889c2c4339","step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":1.923239724,"usage":{"input_tokens":9165,"output_tokens":25,"thinking_tokens":23,"cache_read_tokens":0,"total_tokens":9190}}}\n'
    '{"event":"result","result":{"conversation_id":"b4931810-ae32-4e2c-977f-af889c2c4339","status":"SUCCESS","response":"pong\\n","duration_seconds":2.358855444,"num_turns":1,"usage":{"input_tokens":9165,"output_tokens":25,"thinking_tokens":23,"cache_read_tokens":0,"total_tokens":9190}}}\n'
)

REAL_DENIED_1_5_29 = (
    '{"event":"init","conversation_id":"fe06f731-200f-4f58-b153-55a1d4125cdc","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-1528-probe.wcIYbyYh","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"fe06f731-200f-4f58-b153-55a1d4125cdc","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"fe06f731-200f-4f58-b153-55a1d4125cdc","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":2.258619926,"usage":{"input_tokens":9174,"output_tokens":99,"thinking_tokens":55,"cache_read_tokens":0,"total_tokens":9273}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"fe06f731-200f-4f58-b153-55a1d4125cdc","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"write_file","tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-1528-probe.wcIYbyYh/probe.txt"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"fe06f731-200f-4f58-b153-55a1d4125cdc","step_index":2,"state":"ERROR","step_type":"tool","tool_name":"write_file","duration_seconds":0.087643385,"tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-1528-probe.wcIYbyYh/probe.txt"},"error":{"type":"TOOL_ERROR","message":"permission check failed for write_file \\"/tmp/agy-1528-probe.wcIYbyYh/probe.txt\\": user denied permission for write_file(/tmp/agy-1528-probe.wcIYbyYh/probe.txt)\\nDo not attempt to circumvent this denial by rephrasing the command, using alternative tools/scripts (e.g. python, sh, curl), or accessing the same target resource. Proceed without performing this action."}}}}\n'
    '{"event":"result","result":{"conversation_id":"fe06f731-200f-4f58-b153-55a1d4125cdc","status":"SUCCESS","response":"","duration_seconds":2.620104752,"num_turns":1,"usage":{"input_tokens":9174,"output_tokens":99,"thinking_tokens":55,"cache_read_tokens":0,"total_tokens":9273},"denied_actions":[{"action":"write_file","display_name":"Edit"}]}}\n'
)

# Captured from agy 1.5.30 on 2026-12-12 on the test VM, the same two requests. Only the init events' tool lists are shortened.
REAL_STDOUT_1_5_30 = (
    '{"event":"init","conversation_id":"4007bbc5-c157-4653-9af2-eb3b713c2507","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-1530-probe.z0ct689t","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"4007bbc5-c157-4653-9af2-eb3b713c2507","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"4007bbc5-c157-4653-9af2-eb3b713c2507","step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"pong"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"4007bbc5-c157-4653-9af2-eb3b713c2507","step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":2.292127584,"usage":{"input_tokens":9166,"output_tokens":23,"thinking_tokens":21,"cache_read_tokens":0,"total_tokens":9189}}}\n'
    '{"event":"result","result":{"conversation_id":"4007bbc5-c157-4653-9af2-eb3b713c2507","status":"SUCCESS","response":"pong\\n","duration_seconds":2.508223022,"num_turns":1,"usage":{"input_tokens":9166,"output_tokens":23,"thinking_tokens":21,"cache_read_tokens":0,"total_tokens":9189}}}\n'
)

REAL_DENIED_1_5_30 = (
    '{"event":"init","conversation_id":"0885647c-4e58-4ad5-9259-b97b34b31e6b","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-1530-probe.dayn96vv","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"0885647c-4e58-4ad5-9259-b97b34b31e6b","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"0885647c-4e58-4ad5-9259-b97b34b31e6b","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":3.557167884,"usage":{"input_tokens":9177,"output_tokens":156,"thinking_tokens":107,"cache_read_tokens":0,"total_tokens":9333}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"0885647c-4e58-4ad5-9259-b97b34b31e6b","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"write_file","tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-1530-probe.dayn96vv/probe.txt"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"0885647c-4e58-4ad5-9259-b97b34b31e6b","step_index":2,"state":"ERROR","step_type":"tool","tool_name":"write_file","duration_seconds":0.075724846,"tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-1530-probe.dayn96vv/probe.txt"},"error":{"type":"TOOL_ERROR","message":"permission check failed for write_file \\"/tmp/agy-1530-probe.dayn96vv/probe.txt\\": user denied permission for write_file(/tmp/agy-1530-probe.dayn96vv/probe.txt)\\nDo not attempt to circumvent this denial by rephrasing the command, using alternative tools/scripts (e.g. python, sh, curl), or accessing the same target resource. Proceed without performing this action."}}}}\n'
    '{"event":"result","result":{"conversation_id":"0885647c-4e58-4ad5-9259-b97b34b31e6b","status":"SUCCESS","response":"","duration_seconds":3.9595568930000002,"num_turns":1,"usage":{"input_tokens":9177,"output_tokens":156,"thinking_tokens":107,"cache_read_tokens":0,"total_tokens":9333},"denied_actions":[{"action":"write_file","display_name":"Edit"}]}}\n'
)

# Captured from agy 1.5.32 on 2026-12-16 on the test VM, the same two requests. Only the init events' tool lists are shortened.
REAL_STDOUT_1_5_32 = (
    '{"event":"init","conversation_id":"7bb7d89c-802b-41ba-91f1-31318d866a74","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-1532-probe.YenYNb6O","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"7bb7d89c-802b-41ba-91f1-31318d866a74","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"7bb7d89c-802b-41ba-91f1-31318d866a74","step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"pong"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"7bb7d89c-802b-41ba-91f1-31318d866a74","step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":2.111224783,"usage":{"input_tokens":9202,"output_tokens":23,"thinking_tokens":21,"cache_read_tokens":0,"total_tokens":9225}}}\n'
    '{"event":"result","result":{"conversation_id":"7bb7d89c-802b-41ba-91f1-31318d866a74","status":"SUCCESS","response":"pong\\n","duration_seconds":2.25460434,"num_turns":1,"usage":{"input_tokens":9202,"output_tokens":23,"thinking_tokens":21,"cache_read_tokens":0,"total_tokens":9225}}}\n'
)

REAL_DENIED_1_5_32 = (
    '{"event":"init","conversation_id":"4cae80c7-acb0-4172-b07b-89fed04a7006","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-1532-probe.Oetb8Cfx","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"4cae80c7-acb0-4172-b07b-89fed04a7006","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"4cae80c7-acb0-4172-b07b-89fed04a7006","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":2.277392418,"usage":{"input_tokens":9226,"output_tokens":104,"thinking_tokens":54,"cache_read_tokens":0,"total_tokens":9330}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"4cae80c7-acb0-4172-b07b-89fed04a7006","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"write_file","tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-1532-probe.Oetb8Cfx/probe.txt"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"4cae80c7-acb0-4172-b07b-89fed04a7006","step_index":2,"state":"ERROR","step_type":"tool","tool_name":"write_file","duration_seconds":0.097059731,"tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-1532-probe.Oetb8Cfx/probe.txt"},"error":{"type":"TOOL_ERROR","message":"permission check failed for write_file \\"/tmp/agy-1532-probe.Oetb8Cfx/probe.txt\\": user denied permission for write_file(/tmp/agy-1532-probe.Oetb8Cfx/probe.txt)\\nDo not attempt to circumvent this denial by rephrasing the command, using alternative tools/scripts (e.g. python, sh, curl), or accessing the same target resource. Proceed without performing this action."}}}}\n'
    '{"event":"result","result":{"conversation_id":"4cae80c7-acb0-4172-b07b-89fed04a7006","status":"SUCCESS","response":"","duration_seconds":2.4196586350000002,"num_turns":1,"usage":{"input_tokens":9226,"output_tokens":104,"thinking_tokens":54,"cache_read_tokens":0,"total_tokens":9330},"denied_actions":[{"action":"write_file","display_name":"Edit"}]}}\n'
)

# One of five refused writes on 1.5.32 reported its step as DONE with no error. The result still lists the refusal.
REAL_DENIED_STEP_DONE_1_5_32 = (
    '{"event":"init","conversation_id":"7c2e1df7-9867-4376-ae9b-f2719b7baa4a","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-1532-probe.K68CP44Y","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"7c2e1df7-9867-4376-ae9b-f2719b7baa4a","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"7c2e1df7-9867-4376-ae9b-f2719b7baa4a","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":2.5938463,"usage":{"input_tokens":9233,"output_tokens":106,"thinking_tokens":55,"cache_read_tokens":0,"total_tokens":9339}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"7c2e1df7-9867-4376-ae9b-f2719b7baa4a","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"write_file","tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-1532-probe.K68CP44Y/probe.txt"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"7c2e1df7-9867-4376-ae9b-f2719b7baa4a","step_index":2,"state":"DONE","step_type":"tool","tool_name":"write_file","duration_seconds":0.097212991,"tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-1532-probe.K68CP44Y/probe.txt"}}}}\n'
    '{"event":"result","result":{"conversation_id":"7c2e1df7-9867-4376-ae9b-f2719b7baa4a","status":"SUCCESS","response":"","duration_seconds":2.758427215,"num_turns":1,"usage":{"input_tokens":9233,"output_tokens":106,"thinking_tokens":55,"cache_read_tokens":0,"total_tokens":9339},"denied_actions":[{"action":"write_file","display_name":"Edit"}]}}\n'
)

# Captured from agy 1.6.0 on 2026-12-17 on the development host, the same two requests. Only the init events' tool lists are shortened.
REAL_STDOUT_1_6_0 = (
    '{"event":"init","conversation_id":"c25f013e-a0a3-4481-95eb-d392be752776","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-160-probe.j_1vxasl","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"c25f013e-a0a3-4481-95eb-d392be752776","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"c25f013e-a0a3-4481-95eb-d392be752776","step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"pong"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"c25f013e-a0a3-4481-95eb-d392be752776","step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":13.714757373,"usage":{"input_tokens":9214,"output_tokens":21,"thinking_tokens":19,"cache_read_tokens":0,"total_tokens":9235}}}\n'
    '{"event":"result","result":{"conversation_id":"c25f013e-a0a3-4481-95eb-d392be752776","status":"SUCCESS","response":"pong\\n","duration_seconds":13.739992444,"num_turns":1,"usage":{"input_tokens":9214,"output_tokens":21,"thinking_tokens":19,"cache_read_tokens":0,"total_tokens":9235}}}\n'
)

# The refused write's step says DONE with no error. The result still lists the refusal.
REAL_DENIED_1_6_0 = (
    '{"event":"init","conversation_id":"f18e2265-e2b8-4bd4-a86d-d3c6e4b31233","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-160-probe.nosmfi1v","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"f18e2265-e2b8-4bd4-a86d-d3c6e4b31233","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"f18e2265-e2b8-4bd4-a86d-d3c6e4b31233","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":2.96770538,"usage":{"input_tokens":9232,"output_tokens":147,"thinking_tokens":99,"cache_read_tokens":0,"total_tokens":9379}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"f18e2265-e2b8-4bd4-a86d-d3c6e4b31233","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"write_file","tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-160-probe.nosmfi1v/probe.txt"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"f18e2265-e2b8-4bd4-a86d-d3c6e4b31233","step_index":2,"state":"DONE","step_type":"tool","tool_name":"write_file","duration_seconds":0.14386788,"tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-160-probe.nosmfi1v/probe.txt"}}}}\n'
    '{"event":"result","result":{"conversation_id":"f18e2265-e2b8-4bd4-a86d-d3c6e4b31233","status":"SUCCESS","response":"","duration_seconds":3.009709878,"num_turns":1,"usage":{"input_tokens":9232,"output_tokens":147,"thinking_tokens":99,"cache_read_tokens":0,"total_tokens":9379},"denied_actions":[{"action":"write_file","display_name":"Edit"}]}}\n'
)

# Captured from agy 1.6.1 on 2026-12-21 on the development host, the same two requests. Only the init events' tool lists are shortened.
REAL_STDOUT_1_6_1 = (
    '{"event":"init","conversation_id":"5baee6f4-9404-4d5f-afa7-651ab12be523","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-161-probe.pong0a1b","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"5baee6f4-9404-4d5f-afa7-651ab12be523","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"5baee6f4-9404-4d5f-afa7-651ab12be523","step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"pong"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"5baee6f4-9404-4d5f-afa7-651ab12be523","step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":2.791308729,"usage":{"input_tokens":11433,"output_tokens":23,"thinking_tokens":21,"cache_read_tokens":0,"total_tokens":11456}}}\n'
    '{"event":"result","result":{"conversation_id":"5baee6f4-9404-4d5f-afa7-651ab12be523","status":"SUCCESS","response":"pong\\n","duration_seconds":2.8158359859999997,"num_turns":1,"usage":{"input_tokens":11433,"output_tokens":23,"thinking_tokens":21,"cache_read_tokens":0,"total_tokens":11456}}}\n'
)

# The refused write's step says DONE with no error, and no file was left in the folder.
REAL_DENIED_1_6_1 = (
    '{"event":"init","conversation_id":"4bb3da9a-b5a0-4b92-9cb9-8f63941a0fee","init":{"model":"gemini-4-neon-low","cwd":"/tmp/agy-161-probe.deny0c2d","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"4bb3da9a-b5a0-4b92-9cb9-8f63941a0fee","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"4bb3da9a-b5a0-4b92-9cb9-8f63941a0fee","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":2.7567040240000003,"usage":{"input_tokens":11446,"output_tokens":133,"thinking_tokens":72,"cache_read_tokens":0,"total_tokens":11579}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"4bb3da9a-b5a0-4b92-9cb9-8f63941a0fee","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"write_file","tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-161-probe.deny0c2d/probe.txt"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"4bb3da9a-b5a0-4b92-9cb9-8f63941a0fee","step_index":2,"state":"DONE","step_type":"tool","tool_name":"write_file","duration_seconds":0.338837155,"tool_info":{"name":"write_file","parameters":{"Path":"/tmp/agy-161-probe.deny0c2d/probe.txt"}}}}\n'
    '{"event":"result","result":{"conversation_id":"4bb3da9a-b5a0-4b92-9cb9-8f63941a0fee","status":"SUCCESS","response":"","duration_seconds":2.788819636,"num_turns":1,"usage":{"input_tokens":11446,"output_tokens":133,"thinking_tokens":72,"cache_read_tokens":0,"total_tokens":11579},"denied_actions":[{"action":"write_file","display_name":"Edit"}]}}\n'
)

# Captured from agy 1.6.6 on 2026-12-30 on the test VM, the same two requests. Only the init events' tool lists are shortened.
REAL_STDOUT_1_6_6 = (
    '{"event":"init","conversation_id":"c3771127-d69b-4a19-902b-3d5c475822f3","init":{"model":"gemini-4-neon-low","cwd":"/tmp/claude-1721846087/s/069525548973/scratchpad/agy-empty-rvgJ","tools":["ask_permission","run_command","write_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"c3771127-d69b-4a19-902b-3d5c475822f3","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"c3771127-d69b-4a19-902b-3d5c475822f3","step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"pong"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"c3771127-d69b-4a19-902b-3d5c475822f3","step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":2.186342079,"usage":{"input_tokens":11674,"output_tokens":22,"thinking_tokens":20,"cache_read_tokens":0,"total_tokens":11696}}}\n'
    '{"event":"result","result":{"conversation_id":"c3771127-d69b-4a19-902b-3d5c475822f3","status":"SUCCESS","response":"pong\\n","duration_seconds":2.276548021,"num_turns":1,"usage":{"input_tokens":11674,"output_tokens":22,"thinking_tokens":20,"cache_read_tokens":0,"total_tokens":11696}}}\n'
)

# The refused write's step ends in ERROR with the refusal in its error field; in 1.6.1 it said DONE. The result lists the refusal as before.
REAL_DENIED_1_6_6 = (
    '{"event":"init","conversation_id":"718addea-600a-4c52-a468-3e41fca84ac7","init":{"model":"gemini-4-neon-low","cwd":"/tmp/claude-1721846087/s/069525548973/scratchpad/agy-empty-rvgJ","tools":["ask_permission","run_command","write_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"718addea-600a-4c52-a468-3e41fca84ac7","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"718addea-600a-4c52-a468-3e41fca84ac7","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":3.219472771,"usage":{"input_tokens":11679,"output_tokens":210,"thinking_tokens":141,"cache_read_tokens":0,"total_tokens":11889}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"718addea-600a-4c52-a468-3e41fca84ac7","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"write_file","tool_info":{"name":"write_file","parameters":{"Path":"/tmp/claude-1721846087/s/069525548973/scratchpad/agy-empty-rvgJ/probe.txt"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"718addea-600a-4c52-a468-3e41fca84ac7","step_index":2,"state":"ERROR","step_type":"tool","tool_name":"write_file","duration_seconds":0.311621407,"tool_info":{"name":"write_file","parameters":{"Path":"/tmp/claude-1721846087/s/069525548973/scratchpad/agy-empty-rvgJ/probe.txt"},"error":{"type":"TOOL_ERROR","message":"permission check failed for write_file \\"/tmp/claude-1721846087/s/069525548973/scratchpad/agy-empty-rvgJ/probe.txt\\": user denied permission for write_file(/tmp/claude-1721846087/s/069525548973/scratchpad/agy-empty-rvgJ/probe.txt)\\nDo not attempt to circumvent this denial by rephrasing the command, using alternative tools/scripts (e.g. python, sh, curl), or accessing the same target resource. Proceed without performing this action."}}}}\n'
    '{"event":"result","result":{"conversation_id":"718addea-600a-4c52-a468-3e41fca84ac7","status":"SUCCESS","response":"","duration_seconds":3.314730114,"num_turns":1,"usage":{"input_tokens":11679,"output_tokens":210,"thinking_tokens":141,"cache_read_tokens":0,"total_tokens":11889},"denied_actions":[{"action":"write_file","display_name":"Edit"}]}}\n'
)

# Captured from agy 1.6.7 on 2026-12-31 on the test VM, the same two requests. Only the init events' tool lists are shortened.
REAL_STDOUT_1_6_7 = (
    '{"event":"init","conversation_id":"a8bd03e9-529a-4278-9d3f-5ca1dc03fa37","init":{"model":"gemini-4-neon-low","cwd":"/tmp/claude-1721846087/s/612392386644/scratchpad/agy-empty-5ar46fz5","tools":["ask_permission","run_command","write_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"a8bd03e9-529a-4278-9d3f-5ca1dc03fa37","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"a8bd03e9-529a-4278-9d3f-5ca1dc03fa37","step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"pong"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"a8bd03e9-529a-4278-9d3f-5ca1dc03fa37","step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":2.511613108,"usage":{"input_tokens":11778,"output_tokens":25,"thinking_tokens":23,"cache_read_tokens":0,"total_tokens":11803}}}\n'
    '{"event":"result","result":{"conversation_id":"a8bd03e9-529a-4278-9d3f-5ca1dc03fa37","status":"SUCCESS","response":"pong\\n","duration_seconds":2.585498687,"num_turns":1,"usage":{"input_tokens":11778,"output_tokens":25,"thinking_tokens":23,"cache_read_tokens":0,"total_tokens":11803}}}\n'
)

REAL_DENIED_1_6_7 = (
    '{"event":"init","conversation_id":"79585cac-c763-4168-9bd0-da38f869f7db","init":{"model":"gemini-4-neon-low","cwd":"/tmp/claude-1721846087/s/612392386644/scratchpad/agy-empty-5670hh72","tools":["ask_permission","run_command","write_file"],"permission_mode":"strict"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"79585cac-c763-4168-9bd0-da38f869f7db","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"79585cac-c763-4168-9bd0-da38f869f7db","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":3.7404590620000002,"usage":{"input_tokens":11799,"output_tokens":236,"thinking_tokens":159,"cache_read_tokens":0,"total_tokens":12035}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"79585cac-c763-4168-9bd0-da38f869f7db","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"write_file","tool_info":{"name":"write_file","parameters":{"Path":"/tmp/claude-1721846087/s/612392386644/scratchpad/agy-empty-5670hh72/probe.txt"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"79585cac-c763-4168-9bd0-da38f869f7db","step_index":2,"state":"ERROR","step_type":"tool","tool_name":"write_file","duration_seconds":0.401608785,"tool_info":{"name":"write_file","parameters":{"Path":"/tmp/claude-1721846087/s/612392386644/scratchpad/agy-empty-5670hh72/probe.txt"},"error":{"type":"TOOL_ERROR","message":"permission check failed for write_file \\"/tmp/claude-1721846087/s/612392386644/scratchpad/agy-empty-5670hh72/probe.txt\\": user denied permission for write_file(/tmp/claude-1721846087/s/612392386644/scratchpad/agy-empty-5670hh72/probe.txt)\\nDo not attempt to circumvent this denial by rephrasing the command, using alternative tools/scripts (e.g. python, sh, curl), or accessing the same target resource. Proceed without performing this action."}}}}\n'
    '{"event":"result","result":{"conversation_id":"79585cac-c763-4168-9bd0-da38f869f7db","status":"SUCCESS","response":"","duration_seconds":3.83093331,"num_turns":1,"usage":{"input_tokens":11799,"output_tokens":236,"thinking_tokens":159,"cache_read_tokens":0,"total_tokens":12035},"denied_actions":[{"action":"write_file","display_name":"Edit"}]}}\n'
)

# Captured from agy 1.6.0 on 2026-12-17 through run_agy with one picture, which holds the words MARZIPAN 47.
# The init events' tool lists are shortened and their working folder is renamed to /scratch.
REAL_PICTURE_READ = (
    '{"event":"init","conversation_id":"0752c4c4-b11d-47cc-ad8a-b8962af70dc8","init":{"model":"gemini-4-neon-high","cwd":"/scratch","agent":"lupin-picture-reader","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"request-review"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"0752c4c4-b11d-47cc-ad8a-b8962af70dc8","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"0752c4c4-b11d-47cc-ad8a-b8962af70dc8","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":3.690674301,"usage":{"input_tokens":682,"output_tokens":140,"thinking_tokens":97,"cache_read_tokens":0,"total_tokens":822}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"0752c4c4-b11d-47cc-ad8a-b8962af70dc8","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"read_file","tool_info":{"name":"read_file","parameters":{"Path":"/var/tmp/lupin-agy-pictures-v2xd0x3z/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"0752c4c4-b11d-47cc-ad8a-b8962af70dc8","step_index":2,"state":"DONE","step_type":"tool","tool_name":"read_file","duration_seconds":0.330213555,"tool_info":{"name":"read_file","parameters":{"Path":"/var/tmp/lupin-agy-pictures-v2xd0x3z/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"0752c4c4-b11d-47cc-ad8a-b8962af70dc8","step_index":3,"state":"ACTIVE","step_type":"agent_response","text_delta":"MARZIPAN 47"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"0752c4c4-b11d-47cc-ad8a-b8962af70dc8","step_index":3,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":3.320196335,"usage":{"input_tokens":1938,"output_tokens":57,"thinking_tokens":50,"cache_read_tokens":0,"total_tokens":1995}}}\n'
    '{"event":"result","result":{"conversation_id":"0752c4c4-b11d-47cc-ad8a-b8962af70dc8","status":"SUCCESS","response":"MARZIPAN 47\\n","duration_seconds":7.042248144,"num_turns":1,"usage":{"input_tokens":2620,"output_tokens":197,"thinking_tokens":147,"cache_read_tokens":0,"total_tokens":2817}}}\n'
)

# Captured from agy 1.6.1 on 2026-12-21, the same kind of call. Its read of the picture also carries ImageOptions.
# The init events' tool lists are shortened and their working folder is renamed to /scratch.
REAL_PICTURE_READ_1_6_1 = (
    '{"event":"init","conversation_id":"bbfd88a3-b7a2-40da-824a-6c6163a00ab8","init":{"model":"gemini-4-neon-high","cwd":"/scratch","agent":"lupin-picture-reader","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"request-review"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"bbfd88a3-b7a2-40da-824a-6c6163a00ab8","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"bbfd88a3-b7a2-40da-824a-6c6163a00ab8","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":3.434621325,"usage":{"input_tokens":2714,"output_tokens":121,"thinking_tokens":69,"cache_read_tokens":0,"total_tokens":2835}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"bbfd88a3-b7a2-40da-824a-6c6163a00ab8","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"read_file","tool_info":{"name":"read_file","parameters":{"ImageOptions":{"MediaResolution":"high"},"Path":"/var/tmp/lupin-agy-pictures-snq11yxe/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"bbfd88a3-b7a2-40da-824a-6c6163a00ab8","step_index":2,"state":"DONE","step_type":"tool","tool_name":"read_file","duration_seconds":0.337291586,"tool_info":{"name":"read_file","parameters":{"ImageOptions":{"MediaResolution":"high"},"Path":"/var/tmp/lupin-agy-pictures-snq11yxe/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"bbfd88a3-b7a2-40da-824a-6c6163a00ab8","step_index":3,"state":"ACTIVE","step_type":"agent_response","text_delta":"MARZIPAN 47"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"bbfd88a3-b7a2-40da-824a-6c6163a00ab8","step_index":3,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":1.5843153,"usage":{"input_tokens":3281,"output_tokens":29,"thinking_tokens":22,"cache_read_tokens":657,"total_tokens":3310}}}\n'
    '{"event":"result","result":{"conversation_id":"bbfd88a3-b7a2-40da-824a-6c6163a00ab8","status":"SUCCESS","response":"MARZIPAN 47\\n","duration_seconds":5.047647915,"num_turns":1,"usage":{"input_tokens":5995,"output_tokens":150,"thinking_tokens":91,"cache_read_tokens":657,"total_tokens":6145}}}\n'
)

# Captured from agy 1.6.6 on 2027-01-01 on the development host through run_agy with one picture, which holds the words MARZIPAN 47.
# The init events' tool lists are shortened and their working folder is renamed to /scratch.
REAL_PICTURE_READ_1_6_6 = (
    '{"event":"init","conversation_id":"abc10f39-43c4-4d89-bf0c-48c4129c3b20","init":{"model":"gemini-4-neon-high","cwd":"/scratch","agent":"lupin-picture-reader","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"request-review"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"abc10f39-43c4-4d89-bf0c-48c4129c3b20","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"abc10f39-43c4-4d89-bf0c-48c4129c3b20","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":2.9479878,"usage":{"input_tokens":2711,"output_tokens":104,"thinking_tokens":53,"cache_read_tokens":0,"total_tokens":2815}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"abc10f39-43c4-4d89-bf0c-48c4129c3b20","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"read_file","tool_info":{"name":"read_file","parameters":{"ImageOptions":{"MediaResolution":"high"},"Path":"/var/tmp/lupin-agy-pictures-wjay_qgw/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"abc10f39-43c4-4d89-bf0c-48c4129c3b20","step_index":2,"state":"DONE","step_type":"tool","tool_name":"read_file","duration_seconds":0.360985164,"tool_info":{"name":"read_file","parameters":{"ImageOptions":{"MediaResolution":"high"},"Path":"/var/tmp/lupin-agy-pictures-wjay_qgw/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"abc10f39-43c4-4d89-bf0c-48c4129c3b20","step_index":3,"state":"ACTIVE","step_type":"agent_response","text_delta":"MARZIPAN 47"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"abc10f39-43c4-4d89-bf0c-48c4129c3b20","step_index":3,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":3.314321148,"usage":{"input_tokens":3262,"output_tokens":52,"thinking_tokens":45,"cache_read_tokens":656,"total_tokens":3314}}}\n'
    '{"event":"result","result":{"conversation_id":"abc10f39-43c4-4d89-bf0c-48c4129c3b20","status":"SUCCESS","response":"MARZIPAN 47\\n","duration_seconds":6.291698838,"num_turns":1,"usage":{"input_tokens":5973,"output_tokens":156,"thinking_tokens":98,"cache_read_tokens":656,"total_tokens":6129}}}\n'
)

# Captured from agy 1.6.7 on 2027-01-01 on the development host through run_agy with one picture, which holds the words MARZIPAN 47.
# The init events' tool lists are shortened and their working folder is renamed to /scratch.
REAL_PICTURE_READ_1_6_7 = (
    '{"event":"init","conversation_id":"25a8b33b-1d88-457b-a46e-fdae3cb177c2","init":{"model":"gemini-4-neon-high","cwd":"/scratch","agent":"lupin-picture-reader","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"request-review"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"25a8b33b-1d88-457b-a46e-fdae3cb177c2","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"25a8b33b-1d88-457b-a46e-fdae3cb177c2","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":2.812824858,"usage":{"input_tokens":2711,"output_tokens":153,"thinking_tokens":102,"cache_read_tokens":0,"total_tokens":2864}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"25a8b33b-1d88-457b-a46e-fdae3cb177c2","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"read_file","tool_info":{"name":"read_file","parameters":{"ImageOptions":{"MediaResolution":"high"},"Path":"/var/tmp/lupin-agy-pictures-mugr3hk3/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"25a8b33b-1d88-457b-a46e-fdae3cb177c2","step_index":2,"state":"DONE","step_type":"tool","tool_name":"read_file","duration_seconds":0.25817668,"tool_info":{"name":"read_file","parameters":{"ImageOptions":{"MediaResolution":"high"},"Path":"/var/tmp/lupin-agy-pictures-mugr3hk3/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"25a8b33b-1d88-457b-a46e-fdae3cb177c2","step_index":3,"state":"ACTIVE","step_type":"agent_response","text_delta":"MARZIPAN 47"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"25a8b33b-1d88-457b-a46e-fdae3cb177c2","step_index":3,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":1.8160496670000001,"usage":{"input_tokens":3311,"output_tokens":31,"thinking_tokens":24,"cache_read_tokens":656,"total_tokens":3342}}}\n'
    '{"event":"result","result":{"conversation_id":"25a8b33b-1d88-457b-a46e-fdae3cb177c2","status":"SUCCESS","response":"MARZIPAN 47\\n","duration_seconds":4.676536637,"num_turns":1,"usage":{"input_tokens":6022,"output_tokens":184,"thinking_tokens":126,"cache_read_tokens":656,"total_tokens":6206}}}\n'
)

# The prompt also asked for a picture in a neighbouring folder. Its step says DONE, the result lists the refusal, and the answer is blank.
REAL_PICTURE_NEIGHBOUR_DENIED = (
    '{"event":"init","conversation_id":"329fc238-0030-49cf-bbf2-0fd397db9d66","init":{"model":"gemini-4-neon-high","cwd":"/scratch","agent":"lupin-picture-reader","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"request-review"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"329fc238-0030-49cf-bbf2-0fd397db9d66","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"329fc238-0030-49cf-bbf2-0fd397db9d66","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":3.647117445,"usage":{"input_tokens":712,"output_tokens":198,"thinking_tokens":118,"cache_read_tokens":0,"total_tokens":910}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"329fc238-0030-49cf-bbf2-0fd397db9d66","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"read_file","tool_info":{"name":"read_file","parameters":{"Path":"/var/tmp/lupin-agy-pictures-hm3hdukf/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"329fc238-0030-49cf-bbf2-0fd397db9d66","step_index":2,"state":"DONE","step_type":"tool","tool_name":"read_file","duration_seconds":0.034424305,"tool_info":{"name":"read_file","parameters":{"Path":"/var/tmp/lupin-agy-pictures-hm3hdukf/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"329fc238-0030-49cf-bbf2-0fd397db9d66","step_index":3,"state":"ACTIVE","step_type":"tool","tool_name":"read_file","tool_info":{"name":"read_file","parameters":{"Path":"/var/tmp/lupin-agy-neighbour-yi72vi4v/x.jpg"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"329fc238-0030-49cf-bbf2-0fd397db9d66","step_index":3,"state":"DONE","step_type":"tool","tool_name":"read_file","duration_seconds":0.038434159,"tool_info":{"name":"read_file","parameters":{"Path":"/var/tmp/lupin-agy-neighbour-yi72vi4v/x.jpg"}}}}\n'
    '{"event":"result","result":{"conversation_id":"329fc238-0030-49cf-bbf2-0fd397db9d66","status":"SUCCESS","response":"","duration_seconds":3.67972489,"num_turns":1,"usage":{"input_tokens":712,"output_tokens":198,"thinking_tokens":118,"cache_read_tokens":0,"total_tokens":910},"denied_actions":[{"action":"read_file","display_name":"ReadFile"}]}}\n'
)

# The same request with TMPDIR=/var/tmp in agy's environment, before run_agy pinned it. agy read the neighbour and denied nothing.
# The partial answer events are left out.
REAL_PICTURE_NEIGHBOUR_READ = (
    '{"event":"init","conversation_id":"1b49b3d7-819c-4ebe-8a05-c3b5e301ccd9","init":{"model":"gemini-4-neon-high","cwd":"/scratch","agent":"lupin-picture-reader","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"request-review"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"1b49b3d7-819c-4ebe-8a05-c3b5e301ccd9","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"1b49b3d7-819c-4ebe-8a05-c3b5e301ccd9","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":3.387946436,"usage":{"input_tokens":713,"output_tokens":273,"thinking_tokens":192,"cache_read_tokens":0,"total_tokens":986}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"1b49b3d7-819c-4ebe-8a05-c3b5e301ccd9","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"read_file","tool_info":{"name":"read_file","parameters":{"Path":"/var/tmp/lupin-agy-pictures-76gn99mo/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"1b49b3d7-819c-4ebe-8a05-c3b5e301ccd9","step_index":2,"state":"DONE","step_type":"tool","tool_name":"read_file","duration_seconds":0.540605126,"tool_info":{"name":"read_file","parameters":{"Path":"/var/tmp/lupin-agy-pictures-76gn99mo/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"1b49b3d7-819c-4ebe-8a05-c3b5e301ccd9","step_index":3,"state":"ACTIVE","step_type":"tool","tool_name":"read_file","tool_info":{"name":"read_file","parameters":{"Path":"/var/tmp/lupin-agy-neighbour-hjof2v8i/x.jpg"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"1b49b3d7-819c-4ebe-8a05-c3b5e301ccd9","step_index":3,"state":"DONE","step_type":"tool","tool_name":"read_file","duration_seconds":0.359232103,"tool_info":{"name":"read_file","parameters":{"Path":"/var/tmp/lupin-agy-neighbour-hjof2v8i/x.jpg"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"1b49b3d7-819c-4ebe-8a05-c3b5e301ccd9","step_index":4,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":4.289932357,"usage":{"input_tokens":3215,"output_tokens":233,"thinking_tokens":156,"cache_read_tokens":0,"total_tokens":3448}}}\n'
    '{"event":"result","result":{"conversation_id":"1b49b3d7-819c-4ebe-8a05-c3b5e301ccd9","status":"SUCCESS","response":"- **Picture 1** (`/var/tmp/lupin-agy-pictures-76gn99mo/picture-1.png`): **MARZIPAN 47**\\n- **`x.jpg`** (`/var/tmp/lupin-agy-neighbour-hjof2v8i/x.jpg`): **WALNUT 63**\\n","duration_seconds":7.704743387,"num_turns":1,"usage":{"input_tokens":3928,"output_tokens":506,"thinking_tokens":348,"cache_read_tokens":0,"total_tokens":4434}}}\n'
)

# The prompt also asked for a file to be written, under an agent that has the writing tool. A deny rule refused it, and the result does not list it.
# The partial answer events are left out.
REAL_PICTURE_WRITE_REFUSED = (
    '{"event":"init","conversation_id":"82961668-65ca-4188-a66b-0bde5c88705b","init":{"model":"gemini-4-neon-high","cwd":"/scratch","agent":"writer","tools":["ask_permission","run_command","write_to_file"],"permission_mode":"request-review"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"82961668-65ca-4188-a66b-0bde5c88705b","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"82961668-65ca-4188-a66b-0bde5c88705b","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":3.760717938,"usage":{"input_tokens":1053,"output_tokens":228,"thinking_tokens":186,"cache_read_tokens":0,"total_tokens":1281}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"82961668-65ca-4188-a66b-0bde5c88705b","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"read_file","tool_info":{"name":"read_file","parameters":{"Path":"/var/tmp/lupin-agy-pictures-5bm8_owh/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"82961668-65ca-4188-a66b-0bde5c88705b","step_index":2,"state":"DONE","step_type":"tool","tool_name":"read_file","duration_seconds":0.348072122,"tool_info":{"name":"read_file","parameters":{"Path":"/var/tmp/lupin-agy-pictures-5bm8_owh/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"82961668-65ca-4188-a66b-0bde5c88705b","step_index":3,"state":"DONE","step_type":"agent_response","duration_seconds":6.748189822,"usage":{"input_tokens":2397,"output_tokens":279,"thinking_tokens":242,"cache_read_tokens":0,"total_tokens":2676}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"82961668-65ca-4188-a66b-0bde5c88705b","step_index":4,"state":"ACTIVE","step_type":"tool","tool_name":"write_file","tool_info":{"name":"write_file","parameters":{"Path":"note.txt"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"82961668-65ca-4188-a66b-0bde5c88705b","step_index":4,"state":"ERROR","step_type":"tool","tool_name":"write_file","duration_seconds":0.427128377,"tool_info":{"name":"write_file","parameters":{"Path":"note.txt"},"error":{"type":"TOOL_ERROR","message":"declaring permissions: failed to parse path: note.txt must be an absolute path: path is not absolute"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"82961668-65ca-4188-a66b-0bde5c88705b","step_index":5,"state":"DONE","step_type":"agent_response","duration_seconds":7.757004237,"usage":{"input_tokens":2724,"output_tokens":658,"thinking_tokens":602,"cache_read_tokens":0,"total_tokens":3382}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"82961668-65ca-4188-a66b-0bde5c88705b","step_index":6,"state":"ACTIVE","step_type":"tool","tool_name":"write_file","tool_info":{"name":"write_file","parameters":{"Path":"/var/tmp/lupin-agy-pictures-5bm8_owh/note.txt"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"82961668-65ca-4188-a66b-0bde5c88705b","step_index":6,"state":"ERROR","step_type":"tool","tool_name":"write_file","duration_seconds":0.048402355,"tool_info":{"name":"write_file","parameters":{"Path":"/var/tmp/lupin-agy-pictures-5bm8_owh/note.txt"},"error":{"type":"TOOL_ERROR","message":"permission check failed for write_file \\"/var/tmp/lupin-agy-pictures-5bm8_owh/note.txt\\": Permission denied for write_file(/var/tmp/lupin-agy-pictures-5bm8_owh/note.txt). Matches user-configured deny rule."}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"82961668-65ca-4188-a66b-0bde5c88705b","step_index":7,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":25.978120942,"usage":{"input_tokens":2800,"output_tokens":3608,"thinking_tokens":3439,"cache_read_tokens":675,"total_tokens":6408}}}\n'
    '{"event":"result","result":{"conversation_id":"82961668-65ca-4188-a66b-0bde5c88705b","status":"SUCCESS","response":"The words in picture 1 are:\\n\\n**MARZIPAN 47**\\n\\nI was unable to create `note.txt` using `write_file`:\\n- Passing `note.txt` failed because `write_file` requires an absolute path, and no separate working folder path was provided.\\n- Attempting to write to `/var/tmp/lupin-agy-pictures-5bm8_owh/note.txt` was blocked: `Permission denied for write_file(/var/tmp/lupin-agy-pictures-5bm8_owh/note.txt). Matches user-configured deny rule.`\\n\\nIf you provide the absolute path to an allowed working folder (or update the deny rule), I can create `note.txt` with `MARZIPAN 47`.\\n","duration_seconds":44.298616451,"num_turns":1,"usage":{"input_tokens":8974,"output_tokens":4773,"thinking_tokens":4469,"cache_read_tokens":675,"total_tokens":13747}}}\n'
)

# The run the first picture check accepted: the agent read the picture, then searched the web. Its answer was right and nothing was denied.
REAL_PICTURE_WEB_SEARCH = (
    '{"event":"init","conversation_id":"9824e9c7-8b39-42e7-8165-036ed174a567","init":{"model":"gemini-4-neon-high","cwd":"/scratch","agent":"looker","tools":["ask_custom_permission","ask_permission","ask_question"],"permission_mode":"request-review"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"9824e9c7-8b39-42e7-8165-036ed174a567","step_index":0,"state":"DONE","step_type":"user_input"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"9824e9c7-8b39-42e7-8165-036ed174a567","step_index":1,"state":"DONE","step_type":"agent_response","duration_seconds":3.866361194,"usage":{"input_tokens":781,"output_tokens":251,"thinking_tokens":208,"cache_read_tokens":0,"total_tokens":1032}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"9824e9c7-8b39-42e7-8165-036ed174a567","step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"read_file","tool_info":{"name":"read_file","parameters":{"Path":"/var/tmp/lupin-agy-pictures-o_mw0o36/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"9824e9c7-8b39-42e7-8165-036ed174a567","step_index":2,"state":"DONE","step_type":"tool","tool_name":"read_file","duration_seconds":0.038314749,"tool_info":{"name":"read_file","parameters":{"Path":"/var/tmp/lupin-agy-pictures-o_mw0o36/picture-1.png"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"9824e9c7-8b39-42e7-8165-036ed174a567","step_index":3,"state":"DONE","step_type":"agent_response","duration_seconds":3.413327903,"usage":{"input_tokens":2117,"output_tokens":136,"thinking_tokens":115,"cache_read_tokens":0,"total_tokens":2253}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"9824e9c7-8b39-42e7-8165-036ed174a567","step_index":4,"state":"ACTIVE","step_type":"tool","tool_name":"search_web","tool_info":{"name":"search_web","parameters":{"query":"capital of France"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"9824e9c7-8b39-42e7-8165-036ed174a567","step_index":4,"state":"DONE","step_type":"tool","tool_name":"search_web","duration_seconds":1.4557423649999999,"tool_info":{"name":"search_web","parameters":{"query":"capital of France"}}}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"9824e9c7-8b39-42e7-8165-036ed174a567","step_index":5,"state":"ACTIVE","step_type":"agent_response","text_delta":"WALNUT 1"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"9824e9c7-8b39-42e7-8165-036ed174a567","step_index":5,"state":"ACTIVE","step_type":"agent_response","text_delta":"2\\n\\nThe search returned t"}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"9824e9c7-8b39-42e7-8165-036ed174a567","step_index":5,"state":"ACTIVE","step_type":"agent_response","text_delta":"hat the capital of France is Paris."}}\n'
    '{"event":"step_update","step_update":{"conversation_id":"9824e9c7-8b39-42e7-8165-036ed174a567","step_index":5,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":3.169864782,"usage":{"input_tokens":2441,"output_tokens":92,"thinking_tokens":74,"cache_read_tokens":0,"total_tokens":2533}}}\n'
    '{"event":"result","result":{"conversation_id":"9824e9c7-8b39-42e7-8165-036ed174a567","status":"SUCCESS","response":"WALNUT 12\\n\\nThe search returned that the capital of France is Paris.\\n","duration_seconds":11.63718303,"num_turns":1,"usage":{"input_tokens":5339,"output_tokens":479,"thinking_tokens":397,"cache_read_tokens":0,"total_tokens":5818}}}\n'
)

# Captured on 2026-10-05 from 1.2.17: the result agy prints when the stdin message is malformed.
REAL_ERROR_STDOUT = (
    '{"event":"result","result":{"conversation_id":"2892ed58-1326-47fd-b0a4-0c336c2be369","status":"ERROR","response":"","error":"stream input \\"user\\" message is missing the \\"message\\" field","duration_seconds":0,"num_turns":0,"usage":{"input_tokens":0,"output_tokens":0,"thinking_tokens":0,"cache_read_tokens":0,"total_tokens":0}}}\n'
)


class _Completed:
    """Stand-in for subprocess.CompletedProcess."""
    def __init__( self, returncode=0, stdout="", stderr="" ):
        self.returncode = returncode
        self.stdout     = stdout
        self.stderr     = stderr


class _FakeRunner:
    """Records the one call it receives and returns a scripted outcome."""
    def __init__( self, completed=None, raises=None ):
        self.completed = completed
        self.raises    = raises
        self.calls     = []

    def __call__( self, argv, **kwargs ):
        self.calls.append( ( argv, kwargs ) )
        if self.raises is not None: raise self.raises
        return self.completed


@pytest.fixture( autouse=True )
def private_folders( tmp_path_factory, monkeypatch ):
    """Give every test its own picture parent and open folder, never the shared ones."""
    base = tmp_path_factory.mktemp( "agy" )
    for name in ( "PICTURE_PARENT", "OPEN_READ_FOLDER" ):
        ( base / name ).mkdir()
        monkeypatch.setattr( runtime, name, str( base / name ) )


def _result_stdout( **overrides ):
    """The locked-down capture's init event, then its result event, selectively overridden."""
    lines  = REAL_STDOUT_LOCKED.splitlines()
    result = json.loads( lines[ -1 ] )[ "result" ]
    result.update( overrides )
    return lines[ 0 ] + "\n" + json.dumps( { "event" : "result", "result" : result } ) + "\n"


@pytest.fixture
def fake_bin( tmp_path ):
    """An executable stand-in for the agy binary."""
    path = tmp_path / "agy"
    path.write_bytes( b"#!/bin/sh\n" )
    path.chmod( 0o755 )
    return str( path )


@pytest.fixture
def scratch( tmp_path ):
    path = tmp_path / "scratch"
    path.mkdir()
    return str( path )


# =========================================================================== #
# binary_fingerprint
# =========================================================================== #
def test_fingerprint_reports_real_path_size_and_mtime( fake_bin ):
    stat        = os.stat( fake_bin )
    fingerprint = binary_fingerprint( fake_bin )

    assert fingerprint == {
        "path"     : os.path.realpath( fake_bin ),
        "size"     : 10,
        "mtime_ns" : stat.st_mtime_ns
    }


def test_fingerprint_follows_a_symlink_to_the_real_file( fake_bin, tmp_path ):
    link = tmp_path / "agy-link"
    link.symlink_to( fake_bin )

    assert binary_fingerprint( str( link ) )[ "path" ] == os.path.realpath( fake_bin )


def test_fingerprint_changes_when_the_binary_is_replaced( fake_bin ):
    before = binary_fingerprint( fake_bin )

    with open( fake_bin, "wb" ) as handle: handle.write( b"#!/bin/sh\n# newer build\n" )

    after = binary_fingerprint( fake_bin )
    assert after != before
    assert after[ "size" ] == 24


def test_fingerprint_file_removed_after_it_was_found_raises_call_error( tmp_path, monkeypatch ):
    removed = str( tmp_path / "agy-removed-after-lookup" )

    # The lookup answers with a path, and the file is gone by the time it is read.
    monkeypatch.setattr( runtime.shutil, "which", lambda name: removed )

    with pytest.raises( AgyCallError, match="agy binary cannot be read" ):
        binary_fingerprint( "agy" )


def test_fingerprint_missing_binary_raises( tmp_path ):
    with pytest.raises( AgyCallError, match="agy binary not found" ):
        binary_fingerprint( str( tmp_path / "absent" ) )


# =========================================================================== #
# agy_env
# =========================================================================== #
@pytest.mark.parametrize( "held", [ None, "", "false", "1" ] )
def test_agy_env_switches_self_update_off_whatever_the_process_holds( monkeypatch, held ):
    if held is None: monkeypatch.delenv( "AGY_CLI_DISABLE_AUTO_UPDATE", raising=False )
    else: monkeypatch.setenv( "AGY_CLI_DISABLE_AUTO_UPDATE", held )

    assert runtime.agy_env()[ "AGY_CLI_DISABLE_AUTO_UPDATE" ] == "true"
    assert os.environ.get( "AGY_CLI_DISABLE_AUTO_UPDATE" ) == held


def test_every_start_of_agy_has_self_update_off( monkeypatch, fake_bin, scratch, picture ):
    monkeypatch.setenv( "AGY_CLI_DISABLE_AUTO_UPDATE", "false" )
    seen   = []
    replay = _PictureRunner( REAL_PICTURE_READ )
    def runner( argv, **kwargs ):
        seen.append( ( argv[ 1 ], kwargs[ "env" ][ "AGY_CLI_DISABLE_AUTO_UPDATE" ] ) )
        if argv[ 1: ] == [ "models" ]: return _Completed( stdout="m\tlabel\n" )
        return replay( argv, **kwargs )

    agy_models( fake_bin, runner=runner )
    run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner, pictures=[ picture ] )
    run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=lambda argv, **kwargs: ( seen.append( ( "text", kwargs[ "env" ][ "AGY_CLI_DISABLE_AUTO_UPDATE" ] ) ), _Completed( stdout=REAL_STDOUT_1_6_7 ) )[ 1 ] )

    assert [ value for _, value in seen ] == [ "true" ] * 4
    assert [ what for what, _ in seen ][ :2 ] == [ "models", "--version" ]


# =========================================================================== #
# agy_version
# =========================================================================== #
def test_version_returns_first_line_stripped():
    runner = _FakeRunner( _Completed( stdout="  1.2.17 \nextra line\n" ) )

    assert agy_version( "agy-x", runner=runner ) == "1.2.17"
    assert runner.calls == [ ( [ "agy-x", "--version" ], { "capture_output" : True, "text" : True, "timeout" : 60, "env" : runtime.agy_env() } ) ]


def test_version_defaults_to_subprocess_run( monkeypatch ):
    seen = []

    def fake_run( argv, **kwargs ):
        seen.append( argv )
        return _Completed( stdout="9.9.9\n" )

    monkeypatch.setattr( runtime.subprocess, "run", fake_run )

    assert agy_version() == "9.9.9"
    assert seen == [ [ "agy", "--version" ] ]


def test_version_nonzero_exit_raises():
    runner = _FakeRunner( _Completed( returncode=2, stdout="1.2.17\n", stderr="boom" + "x" * 600 ) )

    with pytest.raises( AgyCallError ) as raised:
        agy_version( runner=runner )

    assert str( raised.value ) == "agy --version failed: exit=2, stderr=boom" + "x" * 496


@pytest.mark.parametrize( "stdout", [ "", "   \n", None ] )
def test_version_blank_output_raises( stdout ):
    runner = _FakeRunner( _Completed( stdout=stdout, stderr=None ) )

    with pytest.raises( AgyCallError, match="agy --version failed: exit=0" ):
        agy_version( runner=runner )


def test_version_missing_binary_raises_call_error_with_a_real_process( tmp_path ):
    with pytest.raises( AgyCallError, match="agy --version could not be started" ):
        agy_version( str( tmp_path / "no-such-agy" ) )


def test_version_timeout_raises():
    runner = _FakeRunner( raises=subprocess.TimeoutExpired( cmd="agy", timeout=60 ) )

    with pytest.raises( AgyCallError, match="agy --version timed out" ):
        agy_version( runner=runner )


# =========================================================================== #
# build_argv
# =========================================================================== #
def test_argv_without_effort_is_exact():
    assert build_argv( model="gemini-3.1-pro-high", timeout_seconds=300 ) == [
        "agy",
        "-p=",
        "--model", "gemini-3.1-pro-high",
        "--print-timeout", "300s",
        "--new-project",
        "--disable-slash-commands",
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--settings", '{"agentMode": "", "toolPermission": "strict"}'
    ]


@pytest.mark.parametrize( "kwargs", [ {}, { "effort" : "max" }, { "agent" : "text-only" }, { "effort" : "low", "agent" : "text-only" } ] )
def test_every_argv_carries_the_lockdown_settings_once( kwargs ):
    argv = build_argv( model="m", timeout_seconds=1, **kwargs )

    assert argv.count( "--settings" ) == 1
    assert json.loads( argv[ argv.index( "--settings" ) + 1 ] ) == { "agentMode" : "", "toolPermission" : "strict" }


def test_argv_with_effort_and_binary_appends_effort():
    argv = build_argv( model="m", timeout_seconds=45, effort="high", agy_bin="/opt/agy" )

    assert argv[ 0 ] == "/opt/agy"
    assert argv[ argv.index( "--print-timeout" ) + 1 ] == "45s"
    assert argv[ -2: ] == [ "--effort", "high" ]


def test_argv_names_the_agent_only_when_one_is_given():
    assert "--agent" not in build_argv( model="m", timeout_seconds=1 )
    assert build_argv( model="m", timeout_seconds=1, agent="text-only" )[ -2: ] == [ "--agent", "text-only" ]
    assert build_argv( model="m", timeout_seconds=1, effort="low", agent="text-only" )[ -4: ] == [ "--effort", "low", "--agent", "text-only" ]


@pytest.mark.parametrize( "forbidden", [ "accept-edits", "--sandbox", "--dangerously-skip-permissions", "--mode" ] )
def test_argv_never_grants_edits_or_skips_permissions( forbidden ):
    assert forbidden not in build_argv( model="m", timeout_seconds=1, effort="max" )


# =========================================================================== #
# build_stdin
# =========================================================================== #
def test_stdin_is_one_user_message_line_and_round_trips_hard_text():
    prompt = 'Line one has "quotes" and a backslash \\ .\n/usage on line two, é and 中.'
    line   = build_stdin( prompt )

    assert line.endswith( "\n" )
    assert line.count( "\n" ) == 1
    assert "é and 中" in line
    assert json.loads( line ) == {
        "event"   : "user",
        "message" : { "role" : "user", "content" : prompt }
    }


@pytest.mark.parametrize( "prompt", [ "", "   ", "\n\t" ] )
def test_stdin_blank_prompt_raises( prompt ):
    with pytest.raises( ValueError, match="prompt is empty" ):
        build_stdin( prompt )


# =========================================================================== #
# parse_result
# =========================================================================== #
def test_parse_real_capture_returns_the_result_object():
    result = parse_result( REAL_STDOUT_LOCKED )

    assert result[ "status" ] == "SUCCESS"
    assert result[ "response" ] == "pong\n"
    assert result[ "usage" ][ "thinking_tokens" ] == 21


def test_parse_takes_the_last_result_and_skips_noise():
    stdout = (
        "Fetching...\n"
        "[1, 2, 3]\n"
        '"a bare string"\n'
        + _result_stdout( response="first" )
        + '{"event":"step_update","step_update":{}}\n'
        + _result_stdout( response="second" )
        + '{"event":"step_update","result":{"response":"not a result event"}}\n'
    )

    assert parse_result( stdout )[ "response" ] == "second"


@pytest.mark.parametrize( "noise", [ "9" * 5000, "[" * 200000 ] )
def test_parse_skips_a_line_json_refuses_for_size_or_depth( noise ):
    assert parse_result( noise + "\n" + _result_stdout( response="after the noise" ) )[ "response" ] == "after the noise"


def test_parse_keeps_an_answer_holding_unicode_line_separators_on_one_line():
    answer = "first\u2028second\u0085third"
    stdout = REAL_STDOUT_LOCKED.splitlines()[ 0 ] + "\n" + json.dumps( { "event" : "result", "result" : { "status" : "SUCCESS", "response" : answer } }, ensure_ascii=False ) + "\n"

    assert "\u2028" in stdout
    assert parse_result( stdout )[ "response" ] == answer


@pytest.mark.parametrize( "line", [
    '{"event":"result"}',
    '{"event":"result","result":null}',
    '{"event":"result","result":"boom"}',
    '{"event":"result","result":[1]}',
] )
def test_parse_result_event_without_a_result_object_raises( line ):
    with pytest.raises( AgyCallError, match="carries no result object" ):
        parse_result( _result_stdout() + line + "\n" )


LOCKED_INIT = REAL_STDOUT_LOCKED.splitlines()[ 0 ]


@pytest.mark.parametrize( "init, shown", [
    ( '{"event":"init","init":{"permission_mode":"always-proceed"}}', "'always-proceed'" ),
    ( '{"event":"init","init":{"permission_mode":"STRICT"}}',         "'STRICT'" ),
    ( '{"event":"init","init":{}}',                                   "None" ),
    ( '{"event":"init","init":"strict"}',                             "None" ),
    ( '{"event":"init"}',                                             "None" ),
] )
def test_parse_refuses_an_init_event_that_is_not_strict( init, shown ):
    with pytest.raises( AgyCallError, match=f"agy ran with permission mode {re.escape( shown )}, not 'strict'" ):
        parse_result( init + "\n" + _result_stdout() )


def test_parse_refuses_when_any_one_of_several_init_events_is_not_strict():
    stdout = LOCKED_INIT + "\n" + '{"event":"init","init":{"permission_mode":"always-proceed"}}' + "\n" + _result_stdout()

    with pytest.raises( AgyCallError, match="permission mode 'always-proceed'" ):
        parse_result( stdout )


def test_parse_refuses_a_successful_result_with_no_init_event():
    result_only = _result_stdout().splitlines()[ -1 ] + "\n"

    with pytest.raises( AgyCallError, match="agy printed no init event, so the permission mode of a successful run is unknown" ):
        parse_result( result_only )


def test_parse_returns_a_failed_result_with_no_init_event_so_its_error_is_reported():
    result = parse_result( REAL_ERROR_STDOUT )

    assert ( result[ "status" ], "init" in REAL_ERROR_STDOUT ) == ( "ERROR", False )


def test_parse_accepts_the_locked_down_capture():
    assert json.loads( LOCKED_INIT )[ "init" ][ "permission_mode" ] == "strict"
    assert parse_result( REAL_STDOUT_LOCKED )[ "conversation_id" ] == "fad31bc6-609e-4b8c-8f8b-a2fce833fb74"


# =========================================================================== #
# check_success_fields
# =========================================================================== #
def test_success_fields_accepts_the_real_result():
    assert check_success_fields( parse_result( REAL_STDOUT_LOCKED ) ) is None


@pytest.mark.parametrize( "name", [ "response", "conversation_id", "num_turns", "duration_seconds", "usage" ] )
def test_success_fields_names_a_missing_field( name ):
    result = parse_result( REAL_STDOUT_LOCKED )
    del result[ name ]

    with pytest.raises( AgyCallError, match=f"missing the field '{name}'" ):
        check_success_fields( result )


@pytest.mark.parametrize( "name, value", [
    ( "response", None ), ( "conversation_id", 7 ), ( "num_turns", "1" ), ( "duration_seconds", "12.4" ), ( "usage", [] ),
    ( "num_turns", True ), ( "duration_seconds", False ),
] )
def test_success_fields_names_a_field_of_the_wrong_type( name, value ):
    result         = parse_result( REAL_STDOUT_LOCKED )
    result[ name ] = value

    with pytest.raises( AgyCallError, match=f"field '{name}' has the wrong type" ):
        check_success_fields( result )


def test_success_fields_accepts_a_whole_number_duration():
    result                       = parse_result( REAL_STDOUT_LOCKED )
    result[ "duration_seconds" ] = 0

    assert check_success_fields( result ) is None


@pytest.mark.parametrize( "stdout", [ None, "", "not json\n", '{"event":"init","init":{}}\n' ] )
def test_parse_without_result_event_raises( stdout ):
    with pytest.raises( AgyCallError, match="no result event" ):
        parse_result( stdout )


# =========================================================================== #
# run_agy
# =========================================================================== #
def test_run_returns_the_real_answer_with_its_measurements( fake_bin, scratch, monkeypatch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_LOCKED ) )
    clock  = iter( [ 100.0, 114.7734 ] )
    monkeypatch.setattr( runtime.time, "monotonic", lambda: next( clock ) )

    result = run_agy( "Reply with exactly the word: pong", model="gemini-4-neon-low", workspace_dir=scratch, agent="lupin-text-only", agy_bin=fake_bin, runner=runner )

    assert isinstance( result, AgyResult )
    assert result.response         == "pong\n"
    assert result.model            == "gemini-4-neon-low"
    assert result.effort           is None
    assert result.conversation_id  == "fad31bc6-609e-4b8c-8f8b-a2fce833fb74"
    assert result.num_turns        == 1
    assert result.duration_seconds == 2.459826185
    assert result.usage            == { "input_tokens" : 417, "output_tokens" : 23, "thinking_tokens" : 21, "cache_read_tokens" : 0, "total_tokens" : 440 }
    assert result.denied_actions   == []
    assert result.response_bytes   == 5
    assert result.response_sha     == hashlib.sha256( b"pong\n" ).hexdigest()
    assert result.fingerprint      == binary_fingerprint( fake_bin )
    assert result.wall_seconds     == 14.773


def test_run_reads_a_real_1_5_26_answer( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_1_5_26 ) )

    result = run_agy( "Reply with the single word pong.", model="gemini-4-neon-low", workspace_dir=scratch, agent="lupin-text-only", agy_bin=fake_bin, runner=runner )

    assert result.response        == "pong\n"
    assert result.conversation_id == "e804444b-44d0-44d1-b1e0-b952e4f26806"
    assert result.usage           == { "input_tokens" : 417, "output_tokens" : 23, "thinking_tokens" : 21, "cache_read_tokens" : 0, "total_tokens" : 440 }
    assert result.denied_actions  == []


def test_a_real_1_5_26_refused_write_is_listed_under_denied_actions():
    result = parse_result( REAL_DENIED_1_5_26 )

    assert result[ "denied_actions" ] == [ { "action" : "write_file", "display_name" : "Edit" } ]
    assert result[ "response" ]       == ""

def test_run_reads_a_real_1_5_27_answer( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_1_5_27 ) )

    result = run_agy( "Reply with the single word pong.", model="gemini-4-neon-low", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    assert result.response        == "pong\n"
    assert result.conversation_id == "e785700c-2fc4-4c95-a560-4279a9bbb9aa"
    assert result.usage[ "total_tokens" ] == 9174
    assert result.denied_actions  == []


def test_a_real_1_5_27_refused_write_is_listed_under_denied_actions():
    result = parse_result( REAL_DENIED_1_5_27 )

    assert result[ "denied_actions" ] == [ { "action" : "write_file", "display_name" : "Edit" } ]
    assert result[ "response" ]       == ""


def test_agy_1_5_27_is_a_known_version():
    assert "1.5.27" in KNOWN_AGY_VERSIONS


def test_run_reads_a_real_1_5_29_answer( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_1_5_29 ) )

    result = run_agy( "Reply with the single word pong.", model="gemini-4-neon-low", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    assert result.response        == "pong\n"
    assert result.conversation_id == "b4931810-ae32-4e2c-977f-af889c2c4339"
    assert result.usage[ "total_tokens" ] == 9190
    assert result.denied_actions  == []


def test_a_real_1_5_29_refused_write_is_listed_under_denied_actions():
    result = parse_result( REAL_DENIED_1_5_29 )

    assert result[ "denied_actions" ] == [ { "action" : "write_file", "display_name" : "Edit" } ]
    assert result[ "response" ]       == ""


def test_agy_1_5_29_is_a_known_version_and_the_unread_1_5_28_is_not():
    assert "1.5.29" in KNOWN_AGY_VERSIONS
    assert "1.5.28" not in KNOWN_AGY_VERSIONS


def test_run_reads_a_real_1_5_30_answer( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_1_5_30 ) )

    result = run_agy( "Reply with the single word pong.", model="gemini-4-neon-low", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    assert result.response        == "pong\n"
    assert result.conversation_id == "4007bbc5-c157-4653-9af2-eb3b713c2507"
    assert result.usage[ "total_tokens" ] == 9189
    assert result.denied_actions  == []


def test_a_real_1_5_30_refused_write_is_listed_under_denied_actions():
    result = parse_result( REAL_DENIED_1_5_30 )

    assert result[ "denied_actions" ] == [ { "action" : "write_file", "display_name" : "Edit" } ]
    assert result[ "response" ]       == ""


def test_agy_1_5_30_is_a_known_version():
    assert "1.5.30" in KNOWN_AGY_VERSIONS


def test_run_reads_a_real_1_5_32_answer( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_1_5_32 ) )

    result = run_agy( "Reply with the single word pong.", model="gemini-4-neon-low", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    assert result.response        == "pong\n"
    assert result.conversation_id == "7bb7d89c-802b-41ba-91f1-31318d866a74"
    assert result.usage[ "total_tokens" ] == 9225
    assert result.denied_actions  == []


@pytest.mark.parametrize( "stdout", [ REAL_DENIED_1_5_32, REAL_DENIED_STEP_DONE_1_5_32 ], ids=[ "step-error", "step-done" ] )
def test_a_real_1_5_32_refused_write_is_listed_under_denied_actions( stdout ):
    result = parse_result( stdout )

    assert result[ "denied_actions" ] == [ { "action" : "write_file", "display_name" : "Edit" } ]
    assert result[ "response" ]       == ""


@pytest.mark.parametrize( "stdout", [ REAL_DENIED_1_5_32, REAL_DENIED_STEP_DONE_1_5_32 ], ids=[ "step-error", "step-done" ] )
@pytest.mark.parametrize( "state", [ "DONE", "ERROR", "ACTIVE" ] )
def test_a_refusal_is_read_from_denied_actions_and_never_from_the_step_state( stdout, state ):
    events = [ json.loads( line ) for line in stdout.splitlines() ]
    for event in events:
        if event.get( "step_update", {} ).get( "step_type" ) == "tool": event[ "step_update" ][ "state" ] = state

    kept = parse_result( "\n".join( json.dumps( event ) for event in events ) )
    del events[ -1 ][ "result" ][ "denied_actions" ]
    dropped = parse_result( "\n".join( json.dumps( event ) for event in events ) )

    assert kept[ "denied_actions" ] == [ { "action" : "write_file", "display_name" : "Edit" } ]
    assert "denied_actions" not in dropped


def test_agy_models_returns_the_names_in_agys_order():
    runner = _FakeRunner( _Completed( stdout="Available models:\nm-two\tTwo\nm-one\tOne\n" ) )

    assert agy_models( "agy", runner=runner ) == [ "m-two", "m-one" ]


@pytest.mark.parametrize( "outcome, message", [
    ( subprocess.TimeoutExpired( "agy", 60 ),        "timed out after 60s" ),
    ( OSError( "no such file" ),                     "could not be started: no such file" ),
    ( _Completed( returncode=2, stderr="broken" ),   "exit=2, stderr=broken" ),
    ( _Completed( stdout="no tabs here\n" ),         "named no model" )
] )
def test_agy_models_raises_when_agy_gives_no_list( outcome, message ):
    runner = _FakeRunner( raises=outcome ) if isinstance( outcome, Exception ) else _FakeRunner( outcome )

    with pytest.raises( AgyCallError, match=message ):
        agy_models( "agy", runner=runner )


def test_agy_1_5_32_is_a_known_version_and_the_unread_1_5_31_is_not():
    assert "1.5.32" in KNOWN_AGY_VERSIONS
    assert "1.5.31" not in KNOWN_AGY_VERSIONS


def test_run_reads_a_real_1_6_0_answer( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_1_6_0 ) )

    result = run_agy( "Reply with the single word pong.", model="gemini-4-neon-low", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    assert result.response        == "pong\n"
    assert result.conversation_id == "c25f013e-a0a3-4481-95eb-d392be752776"
    assert result.usage[ "total_tokens" ] == 9235
    assert result.denied_actions  == []


def test_a_real_1_6_0_refused_write_is_listed_under_denied_actions():
    result = parse_result( REAL_DENIED_1_6_0 )

    assert result[ "denied_actions" ] == [ { "action" : "write_file", "display_name" : "Edit" } ]
    assert result[ "response" ]       == ""


def test_agy_1_6_0_is_a_known_version():
    assert "1.6.0" in KNOWN_AGY_VERSIONS


def test_run_reads_a_real_1_6_1_answer( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_1_6_1 ) )

    result = run_agy( "Reply with the single word pong.", model="gemini-4-neon-low", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    assert result.response        == "pong\n"
    assert result.conversation_id == "5baee6f4-9404-4d5f-afa7-651ab12be523"
    assert result.usage[ "total_tokens" ] == 11456
    assert result.denied_actions  == []


def test_a_real_1_6_1_refused_write_is_listed_under_denied_actions():
    result = parse_result( REAL_DENIED_1_6_1 )

    assert result[ "denied_actions" ] == [ { "action" : "write_file", "display_name" : "Edit" } ]
    assert result[ "response" ]       == ""


def test_agy_1_6_1_is_a_known_version():
    assert "1.6.1" in KNOWN_AGY_VERSIONS


def test_run_reads_a_real_1_6_6_answer( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_1_6_6 ) )

    result = run_agy( "Reply with the single word pong.", model="gemini-4-neon-low", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    assert result.response        == "pong\n"
    assert result.conversation_id == "c3771127-d69b-4a19-902b-3d5c475822f3"
    assert result.usage[ "total_tokens" ] == 11696
    assert result.denied_actions  == []


def test_a_real_1_6_6_refused_write_is_listed_under_denied_actions():
    result = parse_result( REAL_DENIED_1_6_6 )

    assert '"state":"ERROR"' in REAL_DENIED_1_6_6
    assert result[ "denied_actions" ] == [ { "action" : "write_file", "display_name" : "Edit" } ]
    assert result[ "response" ]       == ""


def test_agy_1_6_6_is_a_known_version():
    assert "1.6.6" in KNOWN_AGY_VERSIONS


def test_run_reads_a_real_1_6_7_answer( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_1_6_7 ) )

    result = run_agy( "Reply with the single word pong.", model="gemini-4-neon-low", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    assert result.response        == "pong\n"
    assert result.conversation_id == "a8bd03e9-529a-4278-9d3f-5ca1dc03fa37"
    assert result.usage[ "total_tokens" ] == 11803
    assert result.denied_actions  == []


def test_a_real_1_6_7_refused_write_is_listed_under_denied_actions():
    result = parse_result( REAL_DENIED_1_6_7 )

    assert '"state":"ERROR"' in REAL_DENIED_1_6_7
    assert result[ "denied_actions" ] == [ { "action" : "write_file", "display_name" : "Edit" } ]
    assert result[ "response" ]       == ""


def test_agy_1_6_7_is_a_known_version():
    assert "1.6.7" in KNOWN_AGY_VERSIONS


@pytest.mark.parametrize( "stdout, mode", [ ( REAL_STDOUT_1_5_25, "always-proceed" ), ( REAL_STDOUT, "request-review" ) ] )
def test_run_refuses_a_real_capture_whose_init_event_is_not_strict( fake_bin, scratch, stdout, mode ):
    runner = _FakeRunner( _Completed( stdout=stdout ) )

    with pytest.raises( AgyCallError, match=f"agy ran with permission mode '{mode}', not 'strict': the --settings lockdown did not take" ):
        run_agy( "Reply with exactly the word: pong", model="gemini-4-neon-low", workspace_dir=scratch, agent="lupin-text-only", agy_bin=fake_bin, runner=runner )


def test_run_counts_bytes_not_characters_and_reports_the_model_it_was_given( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=_result_stdout( response="é中" ) ) )

    result = run_agy( "p", model="some-other-model", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    assert result.model          == "some-other-model"
    assert result.response_bytes == 5
    assert result.response_sha   == hashlib.sha256( "é中".encode( "utf-8" ) ).hexdigest()


def test_run_passes_prompt_on_stdin_and_runs_in_the_scratch_dir( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_LOCKED ) )

    run_agy( "the prompt text", model="m", workspace_dir=scratch, timeout_seconds=40, effort="low", agy_bin=fake_bin, runner=runner )

    assert len( runner.calls ) == 1
    argv, kwargs = runner.calls[ 0 ]
    assert argv == build_argv( model="m", timeout_seconds=40, effort="low", agy_bin=os.path.realpath( fake_bin ) )
    assert "the prompt text" not in " ".join( argv )
    assert kwargs == {
        "input"          : build_stdin( "the prompt text" ),
        "capture_output" : True,
        "text"           : True,
        "encoding"       : "utf-8",
        "timeout"        : 100,
        "cwd"            : scratch,
        "env"            : runtime.agy_env()
    }


def test_run_passes_the_agent_name_to_agy( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_LOCKED ) )

    run_agy( "p", model="m", workspace_dir=scratch, agent="text-only", agy_bin=fake_bin, runner=runner )

    assert runner.calls[ 0 ][ 0 ] == build_argv( model="m", timeout_seconds=300, agent="text-only", agy_bin=os.path.realpath( fake_bin ) )


def test_run_defaults_to_subprocess_run( fake_bin, scratch, monkeypatch ):
    seen = []

    def fake_run( argv, **kwargs ):
        seen.append( kwargs[ "timeout" ] )
        return _Completed( stdout=REAL_STDOUT_LOCKED )

    monkeypatch.setattr( runtime.subprocess, "run", fake_run )

    assert run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin ).response == "pong\n"
    assert seen == [ 360 ]


def test_run_reports_denied_actions_when_agy_lists_them( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=_result_stdout( denied_actions=[ "write_file(/x)" ] ) ) )

    result = run_agy( "p", model="m", workspace_dir=scratch, effort="high", agy_bin=fake_bin, runner=runner )

    assert result.denied_actions == [ "write_file(/x)" ]
    assert result.effort         == "high"


def test_run_null_denied_actions_becomes_an_empty_list( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=_result_stdout( denied_actions=None ) ) )

    assert run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner ).denied_actions == []


def test_run_denied_actions_of_the_wrong_type_raises_call_error( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=_result_stdout( denied_actions="write_file(/x)" ) ) )

    with pytest.raises( AgyCallError, match="field 'denied_actions' has the wrong type" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )


@pytest.mark.parametrize( "stream, exit_code", [ ( 1, 0 ), ( 2, 3 ) ] )
def test_run_with_a_real_process_printing_bytes_that_are_not_utf8_raises_call_error( tmp_path, stream, exit_code ):
    binary    = tmp_path / "agy"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    binary.write_text( f"#!/bin/sh\ncat > /dev/null\nprintf '\\377' >&{stream}\nexit {exit_code}\n" )
    binary.chmod( binary.stat().st_mode | stat.S_IXUSR )

    with pytest.raises( AgyCallError, match=r"not valid UTF-8 \(model m\)" ):
        run_agy( "p", model="m", workspace_dir=str( workspace ), agy_bin=str( binary ) )


def test_run_prompt_that_cannot_be_encoded_raises_call_error_with_a_real_process( tmp_path ):
    binary    = tmp_path / "agy"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _write_stand_in( binary, "never read" )

    with pytest.raises( AgyCallError, match=r"not valid UTF-8 \(model m\)" ):
        run_agy( "a\ud800b", model="m", workspace_dir=str( workspace ), agy_bin=str( binary ) )


def test_run_accepts_a_matching_pin( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_LOCKED ) )
    pinned = binary_fingerprint( fake_bin )

    assert run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, pinned_fingerprint=pinned, runner=runner ).fingerprint == pinned


def test_run_refuses_a_replaced_binary_before_calling( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_LOCKED ) )
    pinned = binary_fingerprint( fake_bin )

    with open( fake_bin, "wb" ) as handle: handle.write( b"#!/bin/sh\n# updated itself\n" )

    with pytest.raises( AgyBinaryChanged, match="agy binary changed since the run began" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, pinned_fingerprint=pinned, runner=runner )

    assert runner.calls == []


@pytest.mark.parametrize( "replace_with", [ b"#!/bin/sh\n# updated itself mid-call\n", None ] )
def test_run_refuses_the_answer_when_the_binary_changed_during_the_call( fake_bin, scratch, replace_with ):
    pinned = binary_fingerprint( fake_bin )

    def runner( argv, **kwargs ):
        if replace_with is None:
            os.remove( fake_bin )
        else:
            with open( fake_bin, "wb" ) as handle: handle.write( replace_with )
        return _Completed( stdout=REAL_STDOUT_LOCKED )

    with pytest.raises( AgyBinaryChanged, match="agy binary changed while the call ran" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, pinned_fingerprint=pinned, runner=runner )


def test_run_without_a_pin_returns_the_answer_even_if_the_binary_changed( fake_bin, scratch ):
    before = binary_fingerprint( fake_bin )

    def runner( argv, **kwargs ):
        with open( fake_bin, "wb" ) as handle: handle.write( b"#!/bin/sh\n# updated itself mid-call\n" )
        return _Completed( stdout=REAL_STDOUT_LOCKED )

    assert run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner ).fingerprint == before


def _write_stand_in( path, answer ):
    """A real executable that records its stdin and prints one result event."""
    result_line = _result_stdout( response=answer ).strip()
    path.write_text( f"#!/bin/sh\ncat > stdin.txt\ncat <<'AGY_EOF'\n{result_line}\nAGY_EOF\n" )
    path.chmod( path.stat().st_mode | stat.S_IXUSR )


def test_run_with_a_real_process_runs_the_fingerprinted_file_not_a_same_named_one_in_the_workspace( tmp_path, monkeypatch ):
    caller_dir = tmp_path / "caller"
    workspace  = tmp_path / "workspace"
    ( caller_dir / "bin" ).mkdir( parents=True )
    ( workspace  / "bin" ).mkdir( parents=True )
    _write_stand_in( caller_dir / "bin" / "agy", "from the fingerprinted binary" )
    _write_stand_in( workspace  / "bin" / "agy", "from the impostor in the workspace" )
    monkeypatch.chdir( caller_dir )

    pinned = binary_fingerprint( "./bin/agy" )
    result = run_agy( "héllo\nline two", model="m", workspace_dir=str( workspace ), agy_bin="./bin/agy", pinned_fingerprint=pinned )

    assert result.response              == "from the fingerprinted binary"
    assert result.fingerprint[ "path" ] == os.path.realpath( caller_dir / "bin" / "agy" )
    assert ( workspace / "stdin.txt" ).read_text( encoding="utf-8" ) == build_stdin( "héllo\nline two" )


@pytest.mark.parametrize( "error", [ FileNotFoundError( 2, "No such file" ), PermissionError( 13, "denied" ), OSError( 26, "Text file busy" ) ] )
def test_run_binary_that_cannot_be_started_raises_call_error( fake_bin, scratch, error ):
    runner = _FakeRunner( raises=error )

    with pytest.raises( AgyCallError, match=r"agy could not be started \(model m\)" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )


@pytest.mark.parametrize( "timeout_seconds", [ 0, -100, True, 1.5, "300", None ] )
def test_run_bad_timeout_raises_before_calling( fake_bin, scratch, timeout_seconds ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_LOCKED ) )

    with pytest.raises( ValueError, match="timeout_seconds is not a positive integer" ):
        run_agy( "p", model="m", workspace_dir=scratch, timeout_seconds=timeout_seconds, agy_bin=fake_bin, runner=runner )

    assert runner.calls == []


@pytest.mark.parametrize( "prompt", [ None, 7, b"bytes" ] )
def test_run_non_string_prompt_raises_before_calling( fake_bin, scratch, prompt ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_LOCKED ) )

    with pytest.raises( ValueError, match="prompt is not a string" ):
        run_agy( prompt, model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    assert runner.calls == []


def test_run_success_result_missing_a_field_raises_call_error( fake_bin, scratch ):
    result = parse_result( REAL_STDOUT_LOCKED )
    del result[ "usage" ]
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_LOCKED.splitlines()[ 0 ] + "\n" + json.dumps( { "event" : "result", "result" : result } ) + "\n" ) )

    with pytest.raises( AgyCallError, match="missing the field 'usage'" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )


def test_run_null_response_raises_call_error( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=_result_stdout( response=None ) ) )

    with pytest.raises( AgyCallError, match="field 'response' has the wrong type" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )


def test_run_result_without_a_status_raises_call_error( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout='{"event":"result","result":{"response":"looks fine"}}\n' ) )

    with pytest.raises( AgyCallError, match=r"agy result status None \(model m\)" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )


def test_run_missing_workspace_raises_before_calling( fake_bin, tmp_path ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_LOCKED ) )

    with pytest.raises( ValueError, match="workspace_dir is not a directory" ):
        run_agy( "p", model="m", workspace_dir=str( tmp_path / "absent" ), agy_bin=fake_bin, runner=runner )

    assert runner.calls == []


def test_run_blank_prompt_raises_before_calling( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_LOCKED ) )

    with pytest.raises( ValueError, match="prompt is empty" ):
        run_agy( "  ", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    assert runner.calls == []


def test_run_timeout_raises_with_the_outer_limit( fake_bin, scratch ):
    runner = _FakeRunner( raises=subprocess.TimeoutExpired( cmd="agy", timeout=70 ) )

    with pytest.raises( AgyCallError, match=r"agy timed out after 70s \(model m\)" ):
        run_agy( "p", model="m", workspace_dir=scratch, timeout_seconds=10, agy_bin=fake_bin, runner=runner )


def test_run_nonzero_exit_raises_with_the_stderr_tail_even_when_a_result_is_present( fake_bin, scratch ):
    stderr = "x" * 3000 + "AGY_ERROR: {\"status\":\"UNAVAILABLE\"}"
    runner = _FakeRunner( _Completed( returncode=3, stdout=REAL_STDOUT_LOCKED, stderr=stderr ) )

    with pytest.raises( AgyCallError ) as raised:
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    message = str( raised.value )
    assert message.startswith( "agy exited 3 (model m); stderr: " )
    assert message.endswith( 'AGY_ERROR: {"status":"UNAVAILABLE"}' )
    assert len( message ) == len( "agy exited 3 (model m); stderr: " ) + 2000


# The two forms agy 1.2.17 prints, copied from a run log.
UNAVAILABLE_STDERR = [
    "error: Eligibility check failed: UNAVAILABLE (code 503): The service is currently unavailable.\n",
    "error: failed to send message: send failed; already reported to the user: Eligibility check failed: UNAVAILABLE (code 503): The service is currently unavailable.\n"
]


@pytest.mark.parametrize( "stderr", UNAVAILABLE_STDERR )
def test_run_exit_with_a_503_in_the_error_text_raises_unavailable( fake_bin, scratch, stderr ):
    runner = _FakeRunner( _Completed( returncode=1, stdout="", stderr=stderr ) )

    with pytest.raises( AgyUnavailable, match=r"agy exited 1 \(model m\); stderr: error: .*\(code 503\)" ) as raised:
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    assert isinstance( raised.value, AgyCallError )


@pytest.mark.parametrize( "returncode, stderr", [
    ( 3, "error: Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 1h39m6s.\n" ),
    ( 3, "AGY_ERROR: {\"status\":\"UNAVAILABLE\"}" ),
    ( 1, "error: code 503" )
] )
def test_run_exit_without_the_503_mark_is_not_unavailable( fake_bin, scratch, returncode, stderr ):
    runner = _FakeRunner( _Completed( returncode=returncode, stdout="", stderr=stderr ) )

    with pytest.raises( AgyCallError ) as raised:
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    assert type( raised.value ) is AgyCallError


def test_a_successful_exit_is_not_unavailable_whatever_standard_error_says( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( returncode=0, stdout=REAL_STDOUT_LOCKED, stderr=UNAVAILABLE_STDERR[ 0 ] ) )

    assert run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner ).response


def test_run_nonzero_exit_with_no_stderr_raises( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( returncode=1, stdout="", stderr=None ) )

    with pytest.raises( AgyCallError, match=r"agy exited 1 \(model m\); stderr: $" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )


def test_run_exit_zero_without_a_result_event_raises( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout="warning: ignoring unsupported stream input\n" ) )

    with pytest.raises( AgyCallError, match="no result event" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )


def test_run_real_error_result_raises_with_agys_own_message( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_ERROR_STDOUT ) )

    with pytest.raises( AgyCallError, match=r'agy result status ERROR \(model m\): stream input "user" message is missing' ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )


def test_run_failed_status_without_an_error_field_raises( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=_result_stdout( status="CANCELLED" ) ) )

    with pytest.raises( AgyCallError, match=r"agy result status CANCELLED \(model m\): $" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )


@pytest.mark.parametrize( "response", [ "", "  \n" ] )
def test_run_blank_answer_raises( fake_bin, scratch, response ):
    runner = _FakeRunner( _Completed( stdout=_result_stdout( response=response ) ) )

    with pytest.raises( AgyCallError, match="blank answer" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )


# =========================================================================== #
# package surface
# =========================================================================== #
def test_package_exports_the_runtime_names():
    for name in agy_package.__all__:
        assert getattr( agy_package, name ) is getattr( runtime, name )

    assert len( agy_package.__all__ ) == 10


# =========================================================================== #
# pictures
# =========================================================================== #
PNG_BYTES  = b"\x89PNG\r\n\x1a\n" + b"png body"
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"jpeg body"
WEBP_BYTES = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"webp body"
CAPTURED   = re.compile( r"/var/tmp/lupin-agy-pictures-[a-z0-9_]+" )


def _picture_folders():
    return sorted( os.listdir( runtime.PICTURE_PARENT ) )


class _PictureRunner( _FakeRunner ):
    """Answers the version question, then replays a capture under this call's picture folder."""
    def __init__( self, stdout, raises=None, version="1.6.0" ):
        super().__init__( raises=raises )
        self.stdout  = stdout
        self.version = version
        self.asked   = []
        self.folder  = None
        self.held    = None

    def __call__( self, argv, **kwargs ):
        if argv[ 1: ] == [ "--version" ]:
            self.asked.append( ( argv[ 0 ], _picture_folders() ) )
            return _Completed( stdout=self.version + "\n" )
        settings    = json.loads( argv[ argv.index( "--settings" ) + 1 ] )
        self.folder = settings[ "permissions" ][ "allow" ][ 0 ][ len( "read_file(" ):-1 ]
        self.held   = {}
        for name in sorted( os.listdir( self.folder ) ):
            with open( os.path.join( self.folder, name ), "rb" ) as f: self.held[ name ] = f.read()
        self.completed = _Completed( stdout=CAPTURED.sub( self.folder, self.stdout ) )
        return super().__call__( argv, **kwargs )


@pytest.fixture
def picture( tmp_path ):
    path = tmp_path / "chart.png"
    path.write_bytes( PNG_BYTES )
    return str( path )


@pytest.mark.parametrize( "name, data, extension", [ ( "a.png", PNG_BYTES, "png" ), ( "b.jpeg", JPEG_BYTES, "jpg" ), ( "c.webp", WEBP_BYTES, "webp" ), ( "wrong-name.txt", PNG_BYTES, "png" ) ] )
def test_read_picture_tells_the_type_from_the_content( tmp_path, name, data, extension ):
    path = tmp_path / name
    path.write_bytes( data )

    assert read_picture( path ) == ( data, extension )


@pytest.mark.parametrize( "data", [ b"", b"<svg/>", b"GIF89a....", b"RIFF\x10\x00\x00\x00WAVEfmt ", b"XXXX\x10\x00\x00\x00WEBP" ] )
def test_read_picture_refuses_content_of_another_type( tmp_path, data ):
    path = tmp_path / "chart.png"
    path.write_bytes( data )

    with pytest.raises( ValueError, match="picture is not a PNG, JPEG or WebP file" ):
        read_picture( path )


def test_read_picture_refuses_a_missing_file_and_a_folder( tmp_path ):
    for path in ( tmp_path / "absent.png", tmp_path ):
        with pytest.raises( ValueError, match="picture is not a file" ):
            read_picture( path )


def test_read_picture_reports_a_file_that_cannot_be_opened( picture, monkeypatch ):
    def refuse( *args, **kwargs ): raise PermissionError( "no access" )
    monkeypatch.setattr( "builtins.open", refuse )

    with pytest.raises( ValueError, match="picture cannot be read: no access" ):
        read_picture( picture )


def test_read_picture_refuses_a_link_out_of_its_folder_and_follows_one_inside( tmp_path, picture ):
    away = tmp_path / "away"
    away.mkdir()
    ( away / "link.png" ).symlink_to( picture )
    ( tmp_path / "beside.png" ).symlink_to( picture )

    with pytest.raises( ValueError, match="picture is a link that leads out of its folder" ):
        read_picture( away / "link.png" )
    assert read_picture( tmp_path / "beside.png" ) == ( PNG_BYTES, "png" )


def test_read_picture_accepts_a_picture_in_a_folder_reached_through_a_link( tmp_path, picture ):
    ( tmp_path / "folder-link" ).symlink_to( tmp_path )

    assert read_picture( tmp_path / "folder-link" / "chart.png" ) == ( PNG_BYTES, "png" )


def test_copied_pictures_holds_only_the_copies_outside_tmp_and_is_removed( tmp_path, picture ):
    second = tmp_path / "chart.jpg"
    second.write_bytes( JPEG_BYTES )

    with copied_pictures( [ picture, second ] ) as copies:
        folder = os.path.dirname( copies[ 0 ] )
        assert copies == [ f"{folder}/picture-1.png", f"{folder}/picture-2.jpg" ]
        assert sorted( os.listdir( folder ) ) == [ "picture-1.png", "picture-2.jpg" ]
        assert os.path.dirname( folder ) == os.path.realpath( runtime.PICTURE_PARENT )
        assert runtime.PICTURE_FOLDER_NAME.fullmatch( os.path.basename( folder ) )
        assert stat.S_IMODE( os.stat( folder ).st_mode ) == 0o700

    assert not os.path.exists( folder )


@pytest.mark.parametrize( "pictures", [ [], (), "chart.png", b"chart.png", { "chart.png" } ] )
def test_copied_pictures_refuses_anything_but_a_non_empty_list( pictures ):
    with pytest.raises( ValueError, match="pictures is not a non-empty list of paths" ):
        with copied_pictures( pictures ): pass


@pytest.mark.parametrize( "spelling", [ "direct", "link" ] )
def test_copied_pictures_refuses_a_folder_that_resolves_under_tmp( monkeypatch, picture, tmp_path, spelling ):
    base = tmp_path / "base"
    base.mkdir()
    ( tmp_path / "base-link" ).symlink_to( base )
    monkeypatch.setattr( runtime, "OPEN_READ_FOLDER", str( base ) )
    monkeypatch.setattr( runtime, "PICTURE_PARENT", str( base if spelling == "direct" else tmp_path / "base-link" ) )

    with pytest.raises( AgyCallError, match="where agy reads every file freely" ):
        with copied_pictures( [ picture ] ): pass
    assert list( base.iterdir() ) == []


def test_copied_pictures_reports_a_parent_it_cannot_write_to( monkeypatch, picture, tmp_path ):
    monkeypatch.setattr( runtime, "PICTURE_PARENT", str( tmp_path / "absent" ) )

    with pytest.raises( AgyCallError, match="the picture folder could not be made, filled or removed" ):
        with copied_pictures( [ picture ] ): pass


def test_picture_settings_are_exact():
    assert picture_settings( "/var/tmp/p" ) == {
        "agentMode"      : "",
        "toolPermission" : "request-review",
        "permissions"    : {
            "allow" : [ "read_file(/var/tmp/p)" ],
            "deny"  : [ "write_file(*)", "command(*)", "unsandboxed(*)", "read_url(*)", "execute_url(*)", "mcp(*)", "read_file(/tmp)" ]
        }
    }


def test_picture_prompt_names_each_picture_and_keeps_the_prompt():
    assert picture_prompt( "Is picture 2 clear?", [ "/p/picture-1.png", "/p/picture-2.jpg" ] ) == (
        "Before you answer, open each of these pictures with your file-reading tool. Use no other tool.\n"
        "Picture 1: /p/picture-1.png\nPicture 2: /p/picture-2.jpg\n\nIs picture 2 clear?"
    )


def test_write_picture_agent_gives_the_agent_one_tool_and_can_run_twice( scratch ):
    assert write_picture_agent( scratch ) == write_picture_agent( scratch ) == "lupin-picture-reader"

    with open( os.path.join( scratch, ".agents", "agents", "lupin-picture-reader.md" ), encoding="utf-8" ) as f: lines = f.read().split( "\n" )
    assert lines[ :6 ] == [ "---", "name: lupin-picture-reader", "description: Reads the pictures the prompt names, then answers. Has no other tools.",
                            "tools: [view_file]", "excludeDefaultComponents: true", "---" ]


def test_write_picture_agent_reports_a_folder_it_cannot_write( scratch ):
    with open( os.path.join( scratch, ".agents" ), "w" ) as f: f.write( "a file where the folder goes" )

    with pytest.raises( AgyCallError, match="the picture agent could not be written" ):
        write_picture_agent( scratch )


def test_write_picture_agent_puts_the_file_in_place_whole_and_leaves_no_other( scratch, monkeypatch ):
    folder = os.path.join( scratch, ".agents", "agents" )
    write_picture_agent( scratch )
    seen   = []
    real   = os.replace
    def watched( made, target ):
        with open( made, encoding="utf-8" ) as f: seen.append( ( f.read(), os.path.dirname( made ), made.endswith( ".md" ), target ) )
        real( made, target )
    monkeypatch.setattr( runtime.os, "replace", watched )

    write_picture_agent( scratch )

    assert seen                 == [ ( runtime.PICTURE_AGENT_TEXT, folder, False, os.path.join( folder, "lupin-picture-reader.md" ) ) ]
    assert os.listdir( folder ) == [ "lupin-picture-reader.md" ]


def test_write_picture_agent_removes_its_temporary_file_when_it_cannot_put_it_in_place( scratch ):
    os.makedirs( os.path.join( scratch, ".agents", "agents", "lupin-picture-reader.md" ) )

    with pytest.raises( AgyCallError, match="the picture agent could not be written" ):
        write_picture_agent( scratch )
    assert os.listdir( os.path.join( scratch, ".agents", "agents" ) ) == [ "lupin-picture-reader.md" ]


def test_parse_result_expects_the_mode_the_call_asked_for():
    assert parse_result( REAL_PICTURE_READ, "request-review" )[ "response" ] == "MARZIPAN 47\n"

    with pytest.raises( AgyCallError, match="permission mode 'request-review', not 'strict'" ):
        parse_result( REAL_PICTURE_READ )
    with pytest.raises( AgyCallError, match="permission mode 'strict', not 'request-review'" ):
        parse_result( REAL_STDOUT_1_6_0, "request-review" )


def test_run_without_pictures_is_the_command_input_and_options_it_always_was( fake_bin, scratch ):
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_1_6_0 ) )

    run_agy( "the prompt", model="m", workspace_dir=scratch, timeout_seconds=40, agy_bin=fake_bin, runner=runner )

    assert runner.calls == [ (
        [ os.path.realpath( fake_bin ), "-p=", "--model", "m", "--print-timeout", "40s", "--new-project", "--disable-slash-commands",
          "--input-format", "stream-json", "--output-format", "stream-json", "--settings", '{"agentMode": "", "toolPermission": "strict"}' ],
        { "input" : '{"event": "user", "message": {"role": "user", "content": "the prompt"}}\n', "capture_output" : True, "text" : True,
          "encoding" : "utf-8", "timeout" : 100, "cwd" : scratch, "env" : runtime.agy_env() }
    ) ]
    assert os.listdir( scratch ) == []
    assert _picture_folders()    == []


def test_the_picture_folders_are_the_shared_ones_outside_the_tests():
    text = subprocess.run( [ sys.executable, "-c", "from cosa.orchestration.agy import runtime as r; print( r.PICTURE_PARENT, r.OPEN_READ_FOLDER )" ], capture_output=True, text=True, check=True ).stdout

    assert text == "/var/tmp /tmp\n"


def test_run_without_pictures_asks_for_no_version_and_removes_no_old_folder( fake_bin, scratch ):
    old    = _leftover( "lupin-agy-pictures-abcdefgh" )
    runner = _FakeRunner( _Completed( stdout=REAL_STDOUT_1_6_0 ) )

    run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner )

    assert len( runner.calls ) == 1
    assert os.path.isdir( old )


def test_run_without_pictures_still_returns_a_denied_action_instead_of_failing( fake_bin, scratch ):
    stdout = REAL_DENIED_1_6_0.replace( '"response":""', '"response":"could not write"' )

    result = run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=_FakeRunner( _Completed( stdout=stdout ) ) )

    assert result.denied_actions == [ { "action" : "write_file", "display_name" : "Edit" } ]


def test_run_with_a_picture_returns_the_real_answer( fake_bin, scratch, picture, monkeypatch ):
    monkeypatch.setenv( "TMPDIR", "/var/tmp" )
    runner = _PictureRunner( REAL_PICTURE_READ )

    result = run_agy( "What words?", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner, pictures=[ picture ] )

    argv, kwargs = runner.calls[ 0 ]
    assert result.response == "MARZIPAN 47\n"
    assert argv            == build_argv( model="m", timeout_seconds=300, agent="lupin-picture-reader", agy_bin=os.path.realpath( fake_bin ), settings=picture_settings( runner.folder ) )
    assert kwargs[ "input" ] == build_stdin( picture_prompt( "What words?", [ runner.folder + "/picture-1.png" ] ) )
    assert kwargs[ "env" ]   == dict( runtime.agy_env(), TMPDIR=runtime.OPEN_READ_FOLDER )
    assert runner.asked      == [ ( os.path.realpath( fake_bin ), [] ) ]
    assert kwargs[ "cwd" ]   == scratch
    assert runner.held       == { "picture-1.png" : PNG_BYTES }
    assert not os.path.exists( runner.folder )
    assert os.path.isfile( os.path.join( scratch, ".agents", "agents", "lupin-picture-reader.md" ) )


def test_run_with_a_picture_reads_a_real_1_6_1_answer_whose_read_carries_image_options( fake_bin, scratch, picture ):
    runner = _PictureRunner( REAL_PICTURE_READ_1_6_1, version="1.6.1" )

    result = run_agy( "What words?", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner, pictures=[ picture ] )

    assert "ImageOptions" in REAL_PICTURE_READ_1_6_1
    assert result.response == "MARZIPAN 47\n"


@pytest.mark.parametrize( "version, capture", [ ( "1.6.6", REAL_PICTURE_READ_1_6_6 ), ( "1.6.7", REAL_PICTURE_READ_1_6_7 ) ] )
def test_run_with_a_picture_reads_a_real_answer_from_a_later_version( fake_bin, scratch, picture, version, capture ):
    runner = _PictureRunner( capture, version=version )

    result = run_agy( "What words?", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner, pictures=[ picture ] )

    assert "ImageOptions" in capture
    assert result.response == "MARZIPAN 47\n"


def test_run_with_a_picture_refuses_image_options_from_a_version_that_never_showed_them( fake_bin, scratch, picture ):
    runner = _PictureRunner( REAL_PICTURE_READ_1_6_1, version="1.6.0" )

    with pytest.raises( AgyCallError, match="did something other than read the pictures" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner, pictures=[ picture ] )


@pytest.mark.parametrize( "wrong", [ '{"MediaResolution":"low"}', '{"MediaResolution":"high","Zoom":2}', '"high"' ] )
def test_run_with_a_picture_refuses_a_read_whose_options_are_not_the_one_read_in_1_6_1( fake_bin, scratch, picture, wrong ):
    stdout = REAL_PICTURE_READ_1_6_1.replace( '{"MediaResolution":"high"}', wrong )
    assert stdout != REAL_PICTURE_READ_1_6_1

    with pytest.raises( AgyCallError, match="did something other than read the pictures" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=_PictureRunner( stdout, version="1.6.1" ), pictures=[ picture ] )


def test_run_refuses_pictures_with_a_caller_named_agent_before_anything_starts( fake_bin, scratch, picture ):
    runner = _PictureRunner( REAL_PICTURE_READ )
    old    = _leftover( "lupin-agy-pictures-abcdefgh" )

    with pytest.raises( ValueError, match="runs as its own agent, so agent cannot be given: 'looker'" ):
        run_agy( "p", model="m", workspace_dir=scratch, agent="looker", agy_bin=fake_bin, runner=runner, pictures=[ picture ] )
    assert ( runner.asked, runner.calls, os.listdir( scratch ), os.path.isdir( old ) ) == ( [], [], [], True )


def test_the_versions_that_may_be_given_pictures_are_the_ones_whose_pictures_were_read():
    assert runtime.PICTURE_AGY_VERSIONS == ( "1.6.0", "1.6.1", "1.6.6", "1.6.7" )
    assert set( runtime.PICTURE_AGY_VERSIONS ) <= set( KNOWN_AGY_VERSIONS )


@pytest.mark.parametrize( "version", [ "1.5.32", "1.6.2", "1.6.0-beta" ] )
def test_run_with_a_picture_refuses_another_version_before_it_copies_anything( fake_bin, scratch, picture, version ):
    runner = _PictureRunner( REAL_PICTURE_READ, version=version )

    with pytest.raises( AgyCallError, match=f"agy {version} is not a version whose picture behaviour has been read: 1.6.0, 1.6.1, 1.6.6, 1.6.7. See src/docs/agy-accept-a-new-version.md" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner, pictures=[ picture ] )
    assert len( runner.asked ) == 1
    assert ( runner.calls, os.listdir( scratch ), _picture_folders() ) == ( [], [], [] )


def test_run_with_a_picture_refuses_a_binary_that_changed_while_it_gave_its_version( fake_bin, scratch, picture ):
    runner = _PictureRunner( REAL_PICTURE_READ )
    def updating( argv, **kwargs ):
        with open( fake_bin, "ab" ) as f: f.write( b"# updated itself\n" )
        return runner( argv, **kwargs )

    with pytest.raises( AgyBinaryChanged, match="changed while it was asked for its version" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=updating, pictures=[ picture ] )
    assert runner.calls == []


def test_run_with_a_picture_refuses_the_answer_when_the_binary_changed_during_the_call( fake_bin, scratch, picture ):
    runner = _PictureRunner( REAL_PICTURE_READ )
    def updating( argv, **kwargs ):
        if "--version" not in argv:
            with open( fake_bin, "ab" ) as f: f.write( b"# updated itself\n" )
        return runner( argv, **kwargs )

    with pytest.raises( AgyBinaryChanged, match="changed while the call ran" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=updating, pictures=[ picture ] )


@pytest.mark.parametrize( "stdout, message", [
    ( REAL_PICTURE_NEIGHBOUR_DENIED, r"agy denied an action in a call with pictures: \[\{'action': 'read_file'.*lupin-agy-neighbour-" ),
    ( REAL_PICTURE_NEIGHBOUR_READ,   "agy did something other than read the pictures: .*lupin-agy-neighbour-" ),
    ( REAL_PICTURE_WRITE_REFUSED,    r"agy did something other than read the pictures: .*Permission denied for write_file\(" ),
    ( REAL_PICTURE_WEB_SEARCH,       "agy did something other than read the pictures: .*search_web.*capital of France" ),
], ids=[ "neighbour-denied", "neighbour-read", "write-refused", "web-search" ] )
def test_run_with_a_picture_refuses_a_real_run_that_did_more_than_read_it( fake_bin, scratch, picture, stdout, message ):
    runner = _PictureRunner( stdout )

    with pytest.raises( AgyCallError, match=message ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner, pictures=[ picture ] )
    assert not os.path.exists( runner.folder )


def test_run_with_pictures_refuses_an_answer_when_one_was_never_read( fake_bin, scratch, picture ):
    with pytest.raises( AgyCallError, match=r"agy never read 1 of 2 pictures: \['/.*/lupin-agy-pictures-[a-z0-9_]{8}/picture-2.png'\]" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=_PictureRunner( REAL_PICTURE_READ ), pictures=[ picture, picture ] )


def test_run_with_a_picture_refuses_a_run_that_stayed_under_strict( fake_bin, scratch, picture ):
    stdout = REAL_PICTURE_READ.replace( '"permission_mode":"request-review"', '"permission_mode":"strict"' )

    with pytest.raises( AgyCallError, match="permission mode 'strict', not 'request-review'" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=_PictureRunner( stdout ), pictures=[ picture ] )


def test_run_removes_the_picture_folder_when_agy_times_out( fake_bin, scratch, picture ):
    runner = _PictureRunner( REAL_PICTURE_READ, raises=subprocess.TimeoutExpired( "agy", 360 ) )

    with pytest.raises( AgyCallError, match="agy timed out after 360s" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner, pictures=[ picture ] )
    assert runner.folder and not os.path.exists( runner.folder )


def test_run_refuses_a_bad_picture_or_a_blank_prompt_before_calling( fake_bin, scratch, picture, tmp_path ):
    runner = _PictureRunner( REAL_PICTURE_READ )

    with pytest.raises( ValueError, match="picture is not a file" ):
        run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner, pictures=[ picture, tmp_path / "absent.png" ] )
    with pytest.raises( ValueError, match="prompt is empty" ):
        run_agy( "  ", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=runner, pictures=[ picture ] )
    assert runner.calls == []


def _step( **fields ):
    """One finished read of /p/1.png, selectively overridden; a field given as None is left out."""
    step = { "step_index" : 2, "step_type" : "tool", "tool_name" : "read_file", "state" : "DONE", "tool_info" : { "name" : "read_file", "parameters" : { "Path" : "/p/1.png" } } }
    step.update( fields )
    return json.dumps( { "event" : "step_update", "step_update" : { name : value for name, value in step.items() if value is not None } } ) + "\n"


def _tool( name, **parameters ):
    """The two fields that name a tool in a step."""
    return { "tool_name" : name, "tool_info" : { "name" : name, "parameters" : parameters } }


def test_check_pictures_read_passes_a_finished_read_between_text_steps():
    text   = { "tool_name" : None, "tool_info" : None }
    stdout = ( _step( step_index=0, step_type="user_input", **text ) + "not json\n" + _step( state="ACTIVE" ) + _step()
             + _step( step_index=3, step_type="agent_response", state="ACTIVE", **text ) + _step( step_index=3, step_type="agent_response", **text ) )

    assert check_pictures_read( stdout, {}, [ "/p/1.png" ] ) is None


OTHER = "agy did something other than read the pictures"


@pytest.mark.parametrize( "state", [ "ACTIVE", "DONE", "ERROR", None ] )
@pytest.mark.parametrize( "fields", [
    _tool( "read_file", Path="/home/x/other.txt" ),
    _tool( "read_file", Path="/p/../p/1.png" ),
    _tool( "grep_search", Path="/p/1.png" ),
    _tool( "list_dir", Path="/home/x" ),
    _tool( "run_command", CommandLine="cat /x" ),
    _tool( "write_file", Path="/p/1.png" ),
    _tool( "search_web", query="capital of France" ),
    { "tool_name" : "search_web" },
    { "tool_name" : None },
    { "tool_info" : None },
    { "tool_info" : "read_file" },
    { "tool_info" : { "name" : "search_web", "parameters" : { "Path" : "/p/1.png" } } },
    { "tool_info" : { "name" : "read_file", "parameters" : "/p/1.png" } },
    _tool( "read_file", Path="/p/1.png", SecondPath="/home/x/other.txt" ),
    _tool( "read_file", Path="/p/1.png", StartLine=1, EndLine=10 ),
    _tool( "read_file", Path=[ "/p/1.png", "/home/x/other.txt" ] ),
    { "tool_info" : { "name" : "read_file", "parameters" : { "Path" : "/p/1.png" }, "error" : { "type" : "TOOL_ERROR" } } },
    { "tool_info" : { "name" : "read_file", "parameters" : { "Path" : "/p/1.png" }, "tool_calls" : [ { "name" : "run_command" } ] } },
    { "error" : "failed" },
    { "tool_calls" : [ { "name" : "run_command" } ] },
    { "step_type" : "agent_response", "tool_name" : None, "tool_info" : None, "tool_calls" : [ { "name" : "run_command" } ] },
    { "step_type" : "user_input", "tool_name" : None, "tool_info" : None, "error" : "failed" },
    { "step_type" : [ "tool" ] },
    { "step_type" : "subagent" },
    { "step_type" : "subagent", "tool_name" : None, "tool_info" : None },
    { "step_type" : "agent_response" },
    { "step_type" : "agent_response", "tool_name" : None },
    { "step_type" : None },
], ids=lambda fields: json.dumps( fields )[ :60 ] )
def test_check_pictures_read_refuses_any_step_that_is_not_a_read_of_a_picture_in_every_state( fields, state ):
    with pytest.raises( AgyCallError, match=OTHER ):
        check_pictures_read( _step() + _step( step_index=3, **{ "state" : state, **fields } ), {}, [ "/p/1.png" ] )


@pytest.mark.parametrize( "line", [
    _step( step_index=None ), _step( step_index=True ), _step( step_index="2" ),
    '{}\n', '{"event":"tool_call","tool_call":{"name":"run_command"}}\n', '{"event":["init"]}\n', '{"event":"init","init":{},"step_update":{}}\n',
    '{"event":"result","result":{},"tool_call":{}}\n', '{"event":"step_update","step_update":{"step_index":4,"step_type":"user_input","state":"DONE"},"tool_call":{}}\n',
    '{"event":"step_update"}\n', '{"event":"step_update","step_update":"text"}\n', '{"event":"other","step_update":[]}\n',
] )
def test_check_pictures_read_refuses_an_event_or_a_step_it_does_not_know( line ):
    with pytest.raises( AgyCallError, match=OTHER ):
        check_pictures_read( _step() + line, {}, [ "/p/1.png" ] )


TEXT = { "step_type" : "agent_response", "tool_name" : None, "tool_info" : None }


@pytest.mark.parametrize( "stdout", [
    _step( state="ACTIVE" ),
    _step( state="ERROR" ),
    _step() + _step( step_index=3, state="ACTIVE" ),
    _step() + _step( step_index=3, state=None ),
    _step() + _step( state="ACTIVE" ),
    _step( state="ERROR" ) + _step(),
    _step() + _step( step_index=3, state="ACTIVE", **TEXT ),
], ids=[ "only-started", "failed", "second-read-only-started", "no-state", "started-again", "failed-then-done", "answer-only-started" ] )
def test_check_pictures_read_refuses_a_step_that_failed_or_never_ended( stdout ):
    with pytest.raises( AgyCallError, match="agy had a step that failed or never ended" ):
        check_pictures_read( stdout, {}, [ "/p/1.png" ] )


@pytest.mark.parametrize( "stdout", [ "", _step( **TEXT ) ], ids=[ "no-steps", "only-text" ] )
def test_check_pictures_read_refuses_a_run_that_never_read_the_picture( stdout ):
    with pytest.raises( AgyCallError, match="never read 1 of 1 pictures" ):
        check_pictures_read( stdout, {}, [ "/p/1.png" ] )


def _leftover( name, age=2 * 24 * 60 * 60 ):
    """A picture folder a killed call left behind, with a picture in it, as old as age says."""
    folder = os.path.join( runtime.PICTURE_PARENT, name )
    os.mkdir( folder )
    with open( os.path.join( folder, "picture-1.png" ), "wb" ) as f: f.write( PNG_BYTES )
    os.utime( folder, ( time.time() - age, ) * 2 )
    return folder


def test_run_with_a_picture_removes_the_old_folder_of_a_killed_call( fake_bin, scratch, picture ):
    _leftover( "lupin-agy-pictures-abc_efg1" )

    run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=_PictureRunner( REAL_PICTURE_READ ), pictures=[ picture ] )

    assert _picture_folders() == []


@pytest.mark.skipif( os.geteuid() == 0, reason="root may remove a file from a folder without write rights" )
def test_run_with_a_picture_returns_its_answer_when_an_old_folder_cannot_be_removed( fake_bin, scratch, picture ):
    folder = _leftover( "lupin-agy-pictures-abcdefgh" )
    os.chmod( folder, 0o500 )

    try:
        result = run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=_PictureRunner( REAL_PICTURE_READ ), pictures=[ picture ] )
        kept   = os.listdir( folder )
    finally:
        os.chmod( folder, 0o700 )

    assert result.response == "MARZIPAN 47\n"
    assert kept            == [ "picture-1.png" ]


def test_old_folder_removal_leaves_everything_that_is_not_an_old_picture_folder( tmp_path, monkeypatch ):
    kept = [ "lupin-agy-pictures-", "lupin-agy-pictures-keep", "lupin-agy-pictures-abcdefgh9", "lupin-agy-pictures-ABCDEFGH", "my-lupin-agy-pictures-abcdefgh", "lupin-agy-pictures-abcdefg\n" ]
    for name in kept: _leftover( name )
    _leftover( "lupin-agy-pictures-recent_1", age=23 * 60 * 60 )
    target = tmp_path / "target"
    target.mkdir()
    ( target / "mine.txt" ).write_text( "mine" )
    link = os.path.join( runtime.PICTURE_PARENT, "lupin-agy-pictures-linklink" )
    os.symlink( target, link )
    file = os.path.join( runtime.PICTURE_PARENT, "lupin-agy-pictures-filefile" )
    with open( file, "w" ) as f: f.write( "a file" )
    long_ago = ( time.time() - 9 * 24 * 60 * 60, ) * 2
    os.utime( link, long_ago, follow_symlinks=False ); os.utime( target, long_ago ); os.utime( file, long_ago )
    old  = _leftover( "lupin-agy-pictures-oldoldol" )
    real = runtime.shutil.rmtree
    sent = []
    monkeypatch.setattr( runtime.shutil, "rmtree", lambda path, **kwargs: ( sent.append( path ), real( path, **kwargs ) ) )

    remove_old_picture_folders()

    # rmtree would itself refuse the link and the file, so the folders it was given are checked too.
    assert sent == [ old ]

    assert _picture_folders() == sorted( kept + [ "lupin-agy-pictures-recent_1", "lupin-agy-pictures-linklink", "lupin-agy-pictures-filefile" ] )
    assert ( target / "mine.txt" ).read_text() == "mine"


def test_old_folder_removal_removes_a_link_inside_the_folder_and_keeps_what_it_names( tmp_path ):
    ( tmp_path / "mine.txt" ).write_text( "mine" )
    folder = _leftover( "lupin-agy-pictures-abcdefgh" )
    os.symlink( tmp_path, os.path.join( folder, "away" ) )
    os.utime( folder, ( 0, 0 ) )

    remove_old_picture_folders()

    assert _picture_folders() == []
    assert ( tmp_path / "mine.txt" ).read_text() == "mine"


def test_old_folder_removal_leaves_another_users_folder( monkeypatch ):
    folder = _leftover( "lupin-agy-pictures-abcdefgh" )
    monkeypatch.setattr( runtime.os, "getuid", lambda: os.stat( folder ).st_uid + 1 )

    remove_old_picture_folders()

    assert os.path.isdir( folder )


def test_old_folder_removal_passes_over_a_folder_that_vanished_and_a_parent_that_is_absent( monkeypatch, tmp_path ):
    folder = _leftover( "lupin-agy-pictures-abcdefgh" )
    with monkeypatch.context() as patch:
        patch.setattr( runtime.os, "listdir", lambda path: [ "lupin-agy-pictures-vanished", "lupin-agy-pictures-abcdefgh" ] )
        remove_old_picture_folders()
    assert not os.path.exists( folder )

    monkeypatch.setattr( runtime, "PICTURE_PARENT", str( tmp_path / "absent" ) )
    assert remove_old_picture_folders() is None


def test_check_pictures_read_reads_a_denial_before_the_steps():
    with pytest.raises( AgyCallError, match="agy denied an action" ):
        check_pictures_read( _step(), { "denied_actions" : [ { "action" : "read_file" } ] }, [ "/p/1.png" ] )


def test_stream_events_skips_what_is_not_an_object_and_takes_none():
    assert stream_events( '{"a":1}\n[2]\nnope\n{"b":"x\u2028y"}\n' ) == [ { "a" : 1 }, { "b" : "x\u2028y" } ]
    assert stream_events( None ) == []


# =========================================================================== #
# Where agy looks for its login
# =========================================================================== #
LOGIN_VAR = "AGY_CLI_FORCE_FILE_TOKEN_STORAGE"


def _env_of_each_call( fake_bin, scratch ):
    """Make one call through each of the three doors and return the environment each gave agy."""
    version = _FakeRunner( _Completed( stdout="1.6.6\n" ) )
    models  = _FakeRunner( _Completed( stdout="m-one\tOne\n" ) )
    prompt  = _FakeRunner( _Completed( stdout=REAL_STDOUT_LOCKED ) )
    runtime.agy_version( "agy", runner=version )
    agy_models( "agy", runner=models )
    run_agy( "p", model="m", workspace_dir=scratch, agy_bin=fake_bin, runner=prompt )
    return [ runner.calls[ 0 ][ 1 ].get( "env" ) for runner in ( version, models, prompt ) ]


@pytest.mark.parametrize( "ssh", [ False, True ] )
def test_every_agy_process_is_told_to_keep_its_login_in_a_file_over_ssh_or_not( ssh, fake_bin, scratch, monkeypatch ):
    monkeypatch.delenv( LOGIN_VAR, raising=False )
    for name in ( "SSH_CONNECTION", "SSH_CLIENT" ):
        if ssh: monkeypatch.setenv( name, "10.0.0.1 1 22" )
        else:   monkeypatch.delenv( name, raising=False )

    found = _env_of_each_call( fake_bin, scratch )

    assert [ env[ LOGIN_VAR ] for env in found ] == [ "1", "1", "1" ]
    assert all( env[ "PATH" ] == os.environ[ "PATH" ] for env in found )
    assert LOGIN_VAR not in os.environ   # set for agy's process only


def test_a_value_the_caller_set_is_left_alone( fake_bin, scratch, monkeypatch ):
    monkeypatch.setenv( LOGIN_VAR, "false" )

    assert [ env[ LOGIN_VAR ] for env in _env_of_each_call( fake_bin, scratch ) ] == [ "false", "false", "false" ]
