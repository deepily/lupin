"""
The worktree port of the run harness: the frozen server, with only the host as client.

Plan 3, section 7.3 asks for a worktree "with today's frozen server and the client folder empty".
Rick's ruling of 9 December 2026, "Ready-made host", changes that.
Both arms are given the same four pages of the current client and the files they load.
The pages are sign-in, register, profile and change-password. Each arm builds only the notifications client.
So the run's client folder, CLIENT_ROOT, the folder the server serves pages and assets from, starts holding the host and nothing else.
Rick ruled on 11 December 2026 that a login with no usable redirect lands on the notifications page in the run's copy only.
The live app is not changed, so the copy gets that one line changed here.
The tree is cut at the frozen sha, never at the tip of main.
It is not removed when the run ends. The scorer reads the client the run built, and the arbiter janitor sweeps the tree once idle.
"""
import os
import shutil

from cosa.repo.doc_lint import pool_builder
from cosa.utils.worktree_artifacts import provision_worktree_artifacts
from cosa.utils.worktree_venv import provision_worktree_venv
from lupin_mcp.reuse_harness import errors as err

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


class Worktrees:
    """Makes and inspects the worktrees of runs."""

    def __init__( self, repo_root, base_dir=BASE_DIR, venv=provision_worktree_venv, artifacts=provision_worktree_artifacts ):
        """
        Remember where runs are cut from and how a tree is provisioned.

        Requires:
            - repo_root is the main checkout the runs are cut from
            - base_dir is relative to repo_root and is gitignored, so the janitor sweeps it
            - venv and artifacts take a path and return a dict with a status, as the provisioners in cosa.utils do

        Ensures:
            - repo_root is kept as an absolute path, so every tree path returned is absolute
            - nothing is created yet
        """
        self.repo_root = os.path.abspath( repo_root )
        self.base_dir  = base_dir
        self.venv      = venv
        self.artifacts = artifacts

    def create( self, run_id, commit, remove_paths ):
        """
        Cut a worktree at the commit, provision it and leave only the host in the client folder.

        Requires:
            - run_id is a non-empty string with no path separator
            - commit is a full sha
            - remove_paths are relative paths, with no leading slash and no parent step

        Ensures:
            - returns the absolute path of a detached worktree at commit
            - CLIENT_ROOT holds exactly HOST_FILES, each with the commit's content, except LOGIN_FILE, whose fallback is LOGIN_TO
            - every remove path is gone
            - the venv and artifacts were provisioned and reported ok; keys and .env are never linked

        Raises:
            - HarnessError WORKTREE_EXISTS if the path is taken
            - HarnessError WORKTREE_NOT_READY if a provisioner did not report ok, the commit lacks a host file, the login fallback is not found exactly once,
              or a remove path leaves the tree; the tree is removed first, so a retry finds the path free
            - RuntimeError from git if the commit cannot be checked out
        """
        path = os.path.join( self.repo_root, self.base_dir, run_id )
        if os.path.exists( path ): raise err.HarnessError( err.WORKTREE_EXISTS, f"{path} is taken" )
        pool_builder.run_git( self.repo_root, [ "worktree", "add", "--detach", path, commit ] )
        try:
            self._prepare( path, remove_paths )
        except BaseException:
            pool_builder.run_git( self.repo_root, [ "worktree", "remove", "--force", path ] )
            raise
        return path

    def _prepare( self, path, remove_paths ):
        """Provision the new tree, leave only the host as client and remove the arm's paths."""
        for name, provision in ( ( "venv", self.venv ), ( "artifacts", self.artifacts ) ):
            outcome = provision( path )
            if outcome[ "status" ] != READY: raise err.HarnessError( err.WORKTREE_NOT_READY, f"{name} provisioning answered {outcome[ 'status' ]}: {outcome[ 'detail' ]}" )
        client = os.path.join( path, CLIENT_ROOT )
        host   = self._read_host( client )
        shutil.rmtree( client, ignore_errors=True )
        for relative, data in host.items():
            os.makedirs( os.path.dirname( os.path.join( client, relative ) ), exist_ok=True )
            with open( os.path.join( client, relative ), "wb" ) as f: f.write( data )
        for relative in remove_paths: self._remove( path, relative )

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

    def remove( self, path ):
        """
        Delete a worktree this port made, for a dry run that has nothing for the scorer to read.

        Raises:
            - RuntimeError from git if the path is not a worktree of the repository
        """
        pool_builder.run_git( self.repo_root, [ "worktree", "remove", "--force", path ] )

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
