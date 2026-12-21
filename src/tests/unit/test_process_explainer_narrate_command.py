"""The copy-back command the finished card tells a person to run is one the host command has."""

import importlib
import shlex

from cosa.agents.process_explainer import host_command, narrate


def test_the_copy_back_command_names_a_module_that_imports_and_a_subcommand_it_parses( monkeypatch ):
    words = shlex.split( narrate.COPY_BACK_COMMAND.format( run_id="demo-20261221T150000Z-aaaa" ) )
    assert words[ :2 ] == [ "python", "-m" ]
    module = importlib.import_module( words[ 2 ] )
    assert module is host_command
    asked = []
    monkeypatch.setattr( module, "copy_back", lambda run_id, repos: asked.append( run_id ) or ( True, "copied" ) )
    monkeypatch.setattr( module.run_folder, "served_repos", lambda: { } )
    assert module.main( words[ 3: ] ) == module.OK, "the host command's parser refused the subcommand"
    assert asked == [ "demo-20261221T150000Z-aaaa" ]
