"""
The worktree port of the run harness: the frozen server, with only the host as client.

Plan 3, section 7.3 asks for a worktree "with today's frozen server and the client folder empty".
Rick's ruling of 9 December 2026, "Ready-made host", changes that.
Both arms are given the same four pages of the current client and the files they load.
The pages are sign-in, register, profile and change-password. Each arm builds only the notifications client.
So the run's client folder, CLIENT_ROOT, the folder the server serves pages and assets from, starts holding the host and nothing else.
Rick ruled on 31 December 2026 that a build starts from zero, so no arm gets any other file of the current client.
Rick ruled on 11 December 2026 that a login with no usable redirect lands on the notifications page in the run's copy only.
The live app is not changed, so the copy gets that one line changed here.
The tree is cut at the frozen sha, never at the tip of main.

The tree's starting state is a commit of its own, the start commit (section 13.10, the third and fourth build rows).
The start commit has no parent. A run's seat is sent its history, which must not reach the client the arm is to build.
It holds the host, the arm's removals and scrubbed pages, the clean build plan and an empty notes folder.
No arm keeps a test or a page about the current client; which files those are is read from their content (start_tree).
A crew seat's tree is cut from the run's head, so it starts from the same state, never from the frozen commit.
The start commit is named by a ref only this worktree sees, so the tamper check compares the run's work with it.
The tree is locked with a reason that is neither a seat's nor a job's, so the arbiter janitor never sweeps it.
It is not removed when the run ends, because the scorer reads the client the run built.
"""
import json
import os
import re
import shutil
import subprocess

from cosa.repo.doc_lint import pool_builder
from cosa.utils.worktree_artifacts import provision_worktree_artifacts
from cosa.utils.worktree_venv import provision_worktree_venv
from lupin_mcp.reuse_harness import clean_plan
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import start_tree

# R6 of the generic plan: the server mounts this folder at /static and reads its pages from it.
CLIENT_ROOT = "src/lupin_app/static"
BASE_DIR    = ".claude/worktrees"
READY       = "ok"

# The host of the generic plan, round 3, relative to CLIENT_ROOT and sorted: the four pages and every file they load.
HOST_FILES  = ( "css/lupin-base.css", "css/lupin-nav.css", "html/auth/change-password.html", "html/auth/css/auth.css", "html/auth/js/auth.js",
                "html/auth/login.html", "html/auth/profile.html", "html/auth/register.html", "js/lupin-nav.js" )

# The one line the run's copy of the host changes: the login page's fallback when the redirect is missing or unsafe.
LOGIN_FILE  = "html/auth/js/auth.js"
LOGIN_FROM  = "return '/app';"
LOGIN_TO    = "return '/app/notifications';"

# The one setting the run's copy turns on: mock jobs are kept in job history, which the queue tests read. The server a run
# starts reads this file from the run's tree, which it mounts. The line must be the only one that sets the key.
SETTINGS_FILE = "src/conf/lupin-app.ini"
SWITCH_LINE   = re.compile( r"^cj flow persistence keep mock jobs[ \t]*[=:].*$", re.MULTILINE | re.IGNORECASE )
SWITCH_FROM   = "cj flow persistence keep mock jobs = false"
SWITCH_TO     = "cj flow persistence keep mock jobs = true"

# The one setting the run's copy turns off: the prediction engine. It waits on an embedding call before a question card is
# shown and again before the answer is confirmed, for longer than the acceptance tests wait, and no feature needs a forecast.
PREDICTION_LINE = re.compile( r"^prediction engine enabled[ \t]*[=:].*$", re.MULTILINE | re.IGNORECASE )
PREDICTION_FROM = "prediction engine enabled" + " " * 38 + "= true"
PREDICTION_TO   = "prediction engine enabled" + " " * 38 + "= false"
RUN_SWITCHES    = ( ( SWITCH_LINE, SWITCH_FROM, SWITCH_TO ), ( PREDICTION_LINE, PREDICTION_FROM, PREDICTION_TO ) )

# The start commit: who makes it, what it says, the ref that names it and the lock that keeps the janitor off the tree.
START_REF      = "refs/worktree/start"
FROZEN_REF     = "refs/worktree/frozen"
REMOVED_REF    = "refs/worktree/removed"
START_IDENTITY = ( "-c", "user.name=Lupin", "-c", "user.email=lupin@localhost" )
START_MESSAGE  = "Starting state"
LOCK_PREFIX    = "lupin-run:"
GLOB_CHARS     = "*?["
# The harness's own folder, which the content rule leaves alone as the path rules spare it.
SPARED         = start_tree.HARNESS_DIR + "/"


class Worktrees:
    """Makes and inspects the worktrees of runs."""

    def __init__( self, repo_root, base_dir=BASE_DIR, venv=provision_worktree_venv, artifacts=provision_worktree_artifacts, clean=clean_plan.clean ):
        """
        Remember where runs are cut from and how a tree is provisioned.

        Requires:
            - repo_root is the main checkout the runs are cut from
            - base_dir is relative to repo_root and is gitignored, so the janitor sweeps it
            - venv and artifacts take a path and return a dict with a status, as the provisioners in cosa.utils do
            - clean takes the build plan's text and returns its clean copy, or raises HarnessError, as clean_plan.clean does

        Ensures:
            - repo_root is kept as an absolute path, so every tree path returned is absolute
            - nothing is created yet
        """
        self.repo_root = os.path.abspath( repo_root )
        self.base_dir  = base_dir
        self.venv      = venv
        self.artifacts = artifacts
        self.clean     = clean

    def create( self, run_id, commit, remove_paths, start ):
        """
        Cut a worktree at the commit, make its starting state, commit it and lock the tree.

        Requires:
            - run_id is a non-empty string with no path separator
            - commit is a full sha
            - remove_paths are relative paths, folders or fnmatch patterns over the tracked paths, with no leading slash and no parent step
            - start is the arm's { spared, scrub, checks }, as arms.start_of gives it

        Ensures:
            - returns the absolute path of a detached worktree whose head is the start commit, a commit with no parent, made with START_MESSAGE
            - START_REF names the start commit, and FROZEN_REF the commit it was made from, in that worktree alone
            - CLIENT_ROOT holds exactly HOST_FILES, each with the commit's content, except LOGIN_FILE, whose fallback is LOGIN_TO
            - SETTINGS_FILE is the commit's, except the from line of each entry of RUN_SWITCHES, which reads its to line
            - DESELECTED_FILE lists the ids of start[ "deselect" ] whose file is in the tree, and is not written when none is
            - every remove path and every tracked path a remove pattern matches is gone, except the spared paths
            - every markdown file left drops the blocks that name a scrub word, a removed wiki page or a client module outside the host
            - no test and no capability page that start_tree.about_client finds is left, and no file start_tree.media_files names
            - REMOVED_REF lists the files removed for what they hold or are
            - a kept file names a client module outside the host only when it is a server test or a start_tree.CLIENT_KEEP entry covers it
            - clean_plan.CLEAN_PATH holds the clean copy of the build plan, and start_tree.NOTES_README the notes folder's one file
            - for each check, a search of the start commit for its words, case ignored, finds only files on its keep entries
            - the tree is locked with the reason LOCK_PREFIX + run_id
            - the venv and artifacts were provisioned and reported ok; keys and .env are never linked

        Raises:
            - HarnessError WORKTREE_EXISTS if the path is taken
            - HarnessError WORKTREE_NOT_READY if a provisioner did not report ok, the commit lacks a host file or the build plan,
              the login fallback or the switch line is not found exactly once, or a remove path leaves the tree
            - HarnessError PLAN_NOT_CLEAN if the build plan no longer fits the rules of its clean copy
            - HarnessError START_LEAKS naming the files that would name a search word or client module, or the pictures and archives left
            - in every case above the tree is removed first, so a retry finds the path free
            - RuntimeError from git if the commit cannot be checked out
        """
        def finish( path ):
            """Make the arm's starting state and commit it."""
            names = self._prepare( path, remove_paths, start )
            self._commit( path, commit, run_id, start, names )

        return self._cut( run_id, commit, finish )

    def _prepare( self, path, remove_paths, start ):
        """
        Provision the new tree and make its starting state.

        Ensures:
            - only the host is left as client; the arm's paths are removed and its words scrubbed; the plan and the notes folder are added
            - the settings file has the mock-job history switch on and the prediction engine off
            - returns start_tree.client_names of the commit
        """
        self._provision( path )
        plan   = self.clean( self._read_plan( path ) )
        client = os.path.join( path, CLIENT_ROOT )
        host   = self._read_host( client )
        shutil.rmtree( client, ignore_errors=True )
        for relative, data in host.items(): self._write( path, f"{CLIENT_ROOT}/{relative}", data )
        tracked = pool_builder.run_git( path, [ "ls-files", "-z" ] ).decode( "utf-8" ).split( "\0" )[ :-1 ]
        removed = start_tree.removed_paths( tracked, remove_paths, start[ "spared" ] )
        for entry in remove_paths:
            if not any( char in entry for char in GLOB_CHARS ): self._remove( path, entry )
        for relative in removed: self._remove( path, relative )
        names   = start_tree.client_names( tracked, CLIENT_ROOT, HOST_FILES )
        pattern = start_tree.name_pattern( names )
        media   = [ name for name in start_tree.media_files( sorted( set( tracked ) - set( removed ) ) ) if not name.startswith( SPARED ) ]
        found   = self._client_files_of( path, sorted( set( tracked ) - set( removed ) - set( media ) ), pattern )
        found   = sorted( found + media )
        for relative in found: self._remove( path, relative )
        self._set_ref( path, REMOVED_REF, "\n".join( found ) )
        words = tuple( start[ "scrub" ] ) + start_tree.link_words( removed + found )
        for relative in tracked:
            if relative.endswith( start_tree.MARKDOWN ): self._scrub( path, relative, words, pattern )
        # An index entry outlives its page: it names the page by a short link, which no scrub word matches.
        index = start_tree.WIKI_DIR + "INDEX.md"
        pages = { os.path.basename( name )[ :-3 ] for name in set( tracked ) - set( removed + found ) if name.startswith( start_tree.WIKI_DIR ) }
        lines = self._text( path, index ).splitlines( keepends=True )
        kept  = [ line for line in lines if ( entry := start_tree.WIKI_ENTRY.match( line ) ) is None or entry[ 1 ] in pages ]
        if kept != lines: self._write( path, index, "".join( kept ).encode( "utf-8" ) )
        counts = self._text( path, start_tree.PATH_COUNTS )
        if counts:
            table = json.loads( counts )
            table[ "files" ] = { name : count for name, count in table[ "files" ].items() if os.path.isfile( os.path.join( path, name ) ) }
            self._write( path, start_tree.PATH_COUNTS, ( json.dumps( table, indent=2 ) + "\n" ).encode( "utf-8" ) )
        self._write( path, clean_plan.CLEAN_PATH, plan.encode( "utf-8" ) )
        self._write( path, start_tree.NOTES_README, start_tree.NOTES_TEXT.encode( "utf-8" ) )
        self._set_run_switches( path )
        # An id of a removed file deselects nothing, and its parameters can name a client module.
        listed = [ name for name in start.get( "deselect", [] ) if os.path.isfile( os.path.join( path, name.split( "::", 1 )[ 0 ] ) ) ]
        if listed: self._write( path, start_tree.DESELECTED_FILE, "".join( f"{name}\n" for name in listed ).encode( "utf-8" ) )
        return names

    def _client_files_of( self, path, names, pattern ):
        """Return which of these paths are tests or pages about the client."""
        if pattern is None: return []
        roots = start_tree.TEST_ROOTS + ( start_tree.CAPABILITY_DIR, )
        return [ name for name in names if name.startswith( roots ) and not name.startswith( SPARED )
                 and start_tree.about_client( name, self._text( path, name ), pattern, CLIENT_ROOT, HOST_FILES ) ]

    def _text( self, path, relative ):
        """Return a file's text; empty for a link or a path that is no file."""
        target = os.path.join( path, relative )
        if os.path.islink( target ) or not os.path.isfile( target ): return ""
        with open( target, encoding="utf-8", errors="replace" ) as f: return f.read()

    def _set_ref( self, path, ref, text ):
        """Keep a text as a blob that a ref of this worktree alone names."""
        done = subprocess.run( [ "git", "-C", path, "hash-object", "-w", "--stdin" ], input=text.encode( "utf-8" ), capture_output=True, check=True )
        pool_builder.run_git( path, [ "update-ref", ref, done.stdout.decode( "ascii" ).strip() ] )

    def _read_plan( self, path ):
        """
        Return the build plan's text from the new tree, before its folder is removed.

        Raises:
            - HarnessError WORKTREE_NOT_READY when the commit lacks the plan
        """
        source = os.path.join( path, clean_plan.SOURCE )
        if not os.path.isfile( source ): raise err.HarnessError( err.WORKTREE_NOT_READY, f"the commit lacks the build plan {clean_plan.SOURCE}" )
        with open( source, encoding="utf-8" ) as f: return f.read()

    def _set_run_switches( self, path ):
        """
        Set every run switch in the tree's own settings file.

        Raises:
            - HarnessError WORKTREE_NOT_READY when the commit lacks the file, or a switch's key is not set by its from line exactly once
        """
        source = os.path.join( path, SETTINGS_FILE )
        if not os.path.isfile( source ): raise err.HarnessError( err.WORKTREE_NOT_READY, f"the commit lacks the settings file {SETTINGS_FILE}" )
        with open( source, "rb" ) as f: text = f.read().decode( "utf-8" )
        for line, before, after in RUN_SWITCHES:
            found = line.findall( text )
            if found != [ before ]: raise err.HarnessError( err.WORKTREE_NOT_READY, f"{SETTINGS_FILE} sets the switch by {found}, not once by {before!r}" )
            text = line.sub( after, text )
        self._write( path, SETTINGS_FILE, text.encode( "utf-8" ) )

    def _write( self, path, relative, data ):
        """Write bytes to a path of the tree, making its folders."""
        target = os.path.join( path, relative )
        os.makedirs( os.path.dirname( target ), exist_ok=True )
        with open( target, "wb" ) as f: f.write( data )

    def _scrub( self, path, relative, words, pattern ):
        """Drop a markdown file's blocks naming a word or client module; skip links."""
        target = os.path.join( path, relative )
        if os.path.islink( target ) or not os.path.isfile( target ): return
        with open( target, encoding="utf-8" ) as f: text = f.read()
        cleaned = start_tree.scrub( text, words )
        if pattern is not None: cleaned = start_tree.strip_blocks( cleaned, pattern )
        if cleaned != text:
            with open( target, "w", encoding="utf-8" ) as f: f.write( cleaned )

    def _commit( self, path, commit, run_id, start, names ):
        """
        Stage the starting state, commit it with no parent, name it and lock the tree.

        Raises:
            - HarnessError START_LEAKS when a check's words or a client module are named where they may not be; nothing is committed
        """
        pool_builder.run_git( path, [ "add", "-A" ] )
        leaks = sorted( { leak for check in start[ "checks" ] for leak in start_tree.leaks( self._search( path, check[ "search" ] ), check[ "keep" ] ) } )
        if leaks: raise err.HarnessError( err.START_LEAKS, f"{len( leaks )} files would name a search word: {leaks[ :20 ]}" )
        staged = pool_builder.run_git( path, [ "ls-files", "-z" ] ).decode( "utf-8" ).split( "\0" )[ :-1 ]
        media  = start_tree.media_files( staged )
        if media: raise err.HarnessError( err.START_LEAKS, f"{len( media )} pictures, videos, PDFs or archives would stay: {media[ :20 ]}" )
        named = self._client_leaks( path, names )
        if named: raise err.HarnessError( err.START_LEAKS, f"{len( named )} files would name a client module: {named[ :20 ]}" )
        tree = pool_builder.run_git( path, [ "write-tree" ] ).decode( "ascii" ).strip()
        made = pool_builder.run_git( path, [ *START_IDENTITY, "commit-tree", tree, "-m", START_MESSAGE ] ).decode( "ascii" ).strip()
        pool_builder.run_git( path, [ "update-ref", "HEAD", made ] )
        pool_builder.run_git( path, [ "update-ref", START_REF, made ] )
        pool_builder.run_git( path, [ "update-ref", FROZEN_REF, commit ] )
        pool_builder.run_git( self.repo_root, [ "worktree", "lock", "--reason", f"{LOCK_PREFIX}{run_id}", path ] )

    def _client_leaks( self, path, names ):
        """
        Return the staged files that name a client module and may not.

        Raises:
            - RuntimeError when git grep fails
        """
        if not names: return []
        argv = [ "git", "-C", path, "grep", "--cached", "-l", "-I", "-w", "-F", "-z", "-f", "-" ]
        done = subprocess.run( argv, input="".join( f"{name}\n" for name in names ).encode( "utf-8" ), capture_output=True )
        if done.returncode not in ( 0, 1 ): raise RuntimeError( f"git grep failed: {done.stderr.decode( 'utf-8', 'replace' ).strip()}" )
        keep = start_tree.CLIENT_KEEP + ( f"{CLIENT_ROOT}/*", clean_plan.CLEAN_PATH )
        found = done.stdout.decode( "utf-8" ).split( "\0" )[ :-1 ]
        return [ name for name in start_tree.leaks( found, keep ) if not start_tree.is_server_test( name, self._text( path, name ) ) ]

    def _search( self, path, words ):
        """
        Return the staged paths that name a word, case ignored.

        Raises:
            - RuntimeError when git grep fails, which it says by an exit code other than 0 (found) or 1 (none)
        """
        argv = [ "git", "-C", path, "grep", "--cached", "-l", "-i", "-F", "-z" ]
        for word in words: argv.extend( [ "-e", word ] )
        done = subprocess.run( argv, capture_output=True )
        if done.returncode not in ( 0, 1 ): raise RuntimeError( f"git grep failed: {done.stderr.decode( 'utf-8', 'replace' ).strip()}" )
        return done.stdout.decode( "utf-8" ).split( "\0" )[ :-1 ]

    def _read_host( self, client ):
        """
        Read the host's files from the tree's client folder, changing the login fallback.

        Ensures:
            - returns { relative path : bytes } for every name of HOST_FILES; only LOGIN_FILE differs from the commit

        Raises:
            - HarnessError WORKTREE_NOT_READY naming the host files the commit lacks, or the count of the login fallback when it is not one
        """
        missing = [ relative for relative in HOST_FILES if not os.path.isfile( os.path.join( client, relative ) ) ]
        if missing: raise err.HarnessError( err.WORKTREE_NOT_READY, f"the commit lacks the host files {missing}" )
        host = {}
        for relative in HOST_FILES:
            with open( os.path.join( client, relative ), "rb" ) as f: host[ relative ] = f.read()
        text  = host[ LOGIN_FILE ].decode( "utf-8" )
        count = text.count( LOGIN_FROM )
        if count != 1: raise err.HarnessError( err.WORKTREE_NOT_READY, f"{LOGIN_FILE} holds {LOGIN_FROM!r} {count} times, not once" )
        host[ LOGIN_FILE ] = text.replace( LOGIN_FROM, LOGIN_TO ).encode( "utf-8" )
        return host

    def _remove( self, path, relative ):
        """
        Delete one path of the tree: a file, a folder or a symlink. An absent path stays absent.

        Ensures:
            - the path's folder is resolved, its last name is not, so a symlink is removed and what it names is kept
            - a path whose resolved folder is outside the tree is refused before anything is deleted
        """
        joined   = os.path.normpath( os.path.join( path, relative ) )
        location = os.path.join( os.path.realpath( os.path.dirname( joined ) ), os.path.basename( joined ) )
        if not location.startswith( os.path.realpath( path ) + os.sep ): raise err.HarnessError( err.WORKTREE_NOT_READY, f"{relative} leaves the worktree" )
        if os.path.islink( location ): os.remove( location )
        elif os.path.isdir( location ): shutil.rmtree( location )
        elif os.path.exists( location ): os.remove( location )

    def create_plain( self, run_id, commit ):
        """
        Cut a detached, provisioned worktree at the commit and change nothing in it.

        Raises:
            - HarnessError WORKTREE_EXISTS if the path is taken
            - HarnessError WORKTREE_NOT_READY if a provisioner did not report ok, after removing the tree
        """
        return self._cut( run_id, commit, self._provision )

    def _cut( self, run_id, commit, finish ):
        """
        Cut a detached worktree at the commit and call finish( path ) on it.

        Raises:
            - HarnessError WORKTREE_EXISTS if the path is taken
            - whatever finish raises, after removing the tree
        """
        path = os.path.join( self.repo_root, self.base_dir, run_id )
        if os.path.exists( path ): raise err.HarnessError( err.WORKTREE_EXISTS, f"{path} is taken" )
        pool_builder.run_git( self.repo_root, [ "worktree", "add", "--detach", path, commit ] )
        try:
            finish( path )
        except BaseException:
            self.remove( path )
            raise
        return path

    def _provision( self, path ):
        """Link the venv and the artifacts into a new tree, refusing any answer but ready."""
        for name, provision in ( ( "venv", self.venv ), ( "artifacts", self.artifacts ) ):
            outcome = provision( path )
            if outcome[ "status" ] != READY: raise err.HarnessError( err.WORKTREE_NOT_READY, f"{name} provisioning answered {outcome[ 'status' ]}: {outcome[ 'detail' ]}" )

    def remove( self, path ):
        """
        Delete a worktree this port made, locked or not, when the scorer has nothing to read.

        Ensures:
            - the tree, its lock and its start ref are gone

        Raises:
            - RuntimeError from git if the path is not a worktree of the repository
        """
        pool_builder.run_git( self.repo_root, [ "worktree", "remove", "--force", "--force", path ] )

    def client_files( self, path ):
        """
        Return the sorted paths of every file in the client folder of the worktree.

        Ensures:
            - each path is relative to the client folder and uses forward slashes
        """
        client = os.path.join( path, CLIENT_ROOT )
        found  = []
        for folder, _, names in os.walk( client ):
            found.extend( os.path.relpath( os.path.join( folder, name ), client ).replace( os.sep, "/" ) for name in names )
        return sorted( found )

    def exists( self, path, relative ):
        """Say whether the worktree holds the path."""
        return os.path.exists( os.path.join( path, relative ) )
