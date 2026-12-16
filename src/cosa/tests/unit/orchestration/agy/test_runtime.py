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
"""
import hashlib
import json
import os
import re
import stat
import subprocess

import pytest

import cosa.orchestration.agy as agy_package
import cosa.orchestration.agy.runtime as runtime
from cosa.orchestration.agy.runtime import (
    AgyBinaryChanged, AgyCallError, AgyResult,
    AgyUnavailable, KNOWN_AGY_VERSIONS,
    agy_models, agy_version, binary_fingerprint, build_argv, build_stdin, check_success_fields, parse_result, run_agy,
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
# agy_version
# =========================================================================== #
def test_version_returns_first_line_stripped():
    runner = _FakeRunner( _Completed( stdout="  1.2.17 \nextra line\n" ) )

    assert agy_version( "agy-x", runner=runner ) == "1.2.17"
    assert runner.calls == [ ( [ "agy-x", "--version" ], { "capture_output" : True, "text" : True, "timeout" : 60 } ) ]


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
        "cwd"            : scratch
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
