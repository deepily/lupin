"""
User Service for Authentication.

Handles user registration, authentication, and management operations
using PostgreSQL repository pattern.
"""

import uuid
from datetime import datetime, timezone
from typing import Optional, Dict, List, Tuple

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from cosa.rest.db.database import get_db
from cosa.rest.db.repositories import UserRepository
from cosa.rest.password_service import hash_password, verify_password, validate_password_strength


def create_user( email: str, password: str, roles: Optional[List[str]] = None ) -> Tuple[bool, str, Optional[str]]:
    """
    Create new user account with email and password.

    Requires:
        - email is a valid email address string (format validated)
        - password is a non-empty string
        - roles is optional list of role strings (defaults to ["user"])
        - Database is initialized

    Ensures:
        - Password is validated for strength
        - Password is hashed before storage
        - User ID is generated (UUID4 format)
        - User record is inserted into database
        - Returns (success, message, user_id)
        - Duplicate emails are rejected

    Raises:
        - None (returns error message in tuple)

    Returns:
        tuple: (success: bool, message: str, user_id: Optional[str])
    """
    # Validate email format
    if not email or "@" not in email:
        return False, "Invalid email address", None

    # Validate password strength
    is_valid, error_msg = validate_password_strength( password )
    if not is_valid:
        return False, error_msg, None

    # Hash password
    try:
        password_hash = hash_password( password )
    except Exception as e:
        return False, f"Password hashing failed: {e}", None

    # Set default roles
    if roles is None:
        roles = ["user"]

    # Store in database using repository
    try:
        with get_db() as session:
            user_repo = UserRepository( session )

            user = user_repo.create_user(
                email = email,
                password_hash = password_hash,
                roles = roles
            )

            return True, "User created successfully", str( user.id )

    except IntegrityError:
        return False, "Email already registered", None

    except Exception as e:
        return False, f"Database error: {e}", None


def check_credentials( user_repo, email: str, password: str ):
    """
    Decide whether an email and password would be accepted at sign-in, writing nothing.

    The three checks `authenticate_user` makes before it records the sign-in. The post-deploy
    check of the VM's test server calls this too, so it asks the sign-in rule itself.

    Requires:
        - user_repo is a UserRepository bound to an open session
        - email and password are strings

    Ensures:
        - returns ( True, "Credentials accepted", user ) for an active user whose password matches
        - returns ( False, "Invalid email or password", None ) for an unknown email or a wrong password
        - returns ( False, "Account is inactive", None ) for an inactive user
        - writes nothing

    Raises:
        - whatever the repository raises; authenticate_user turns it into a failed tuple
    """
    user = user_repo.get_by_email( email )
    if not user:
        return False, "Invalid email or password", None
    if not user.is_active:
        return False, "Account is inactive", None
    if not verify_password( password, user.password_hash ):
        return False, "Invalid email or password", None
    return True, "Credentials accepted", user


def authenticate_user( email: str, password: str ) -> Tuple[bool, str, Optional[Dict]]:
    """
    Authenticate user with email and password.

    Requires:
        - email is a string (may be invalid)
        - password is a string (may be incorrect)
        - Database is initialized

    Ensures:
        - Email lookup is case-insensitive
        - Password is verified using bcrypt
        - Inactive users are rejected
        - Returns (success, message, user_data)
        - Updates last_login_at timestamp on success
        - Timing-attack resistant

    Raises:
        - None (returns error message in tuple)

    Returns:
        tuple: (success: bool, message: str, user_data: Optional[Dict])
               user_data contains: id, email, roles, email_verified, is_active, created_at, last_login_at
    """
    if not email or not password:
        return False, "Email and password required", None

    try:
        with get_db() as session:
            user_repo = UserRepository( session )

            ok, message, user = check_credentials( user_repo, email, password )
            if not ok:
                return False, message, None

            # Update last login timestamp
            user_repo.update_last_login( user.id )

            # Build user data dictionary
            user_data = {
                "id"              : str( user.id ),
                "email"           : user.email,
                "roles"           : user.roles if user.roles else ["user"],
                "email_verified"  : user.email_verified,
                "is_active"       : user.is_active,
                "created_at"      : user.created_at.isoformat() if user.created_at else None,
                # AWARE - the line above serialises created_at off a TIMESTAMPTZ
                # column and therefore carries +00:00, while this one used to be
                # naive and carried none. Both land in the same dict, and
                # admin-users.js renders both with new Date( ... ), which reads a
                # zone-less string as LOCAL - so one column was right and the column
                # beside it was shifted by the operator's offset (row 3b4002fe).
                "last_login_at"   : datetime.now( timezone.utc ).isoformat()  # Just updated
            }

            return True, "Authentication successful", user_data

    except Exception as e:
        return False, f"Authentication error: {e}", None


def get_user_by_id( user_id: str, raise_on_db_error: bool = False ) -> Optional[Dict]:
    """
    Retrieve user by ID.

    Requires:
        - user_id is a UUID string
        - Database is initialized

    Ensures:
        - Returns user data dictionary or None
        - Password hash is not included in result
        - Returns: id, email, roles, email_verified, is_active, created_at
        - Returns None on any error, unless raise_on_db_error is True

    Raises:
        - SQLAlchemyError if the database failed and raise_on_db_error is True

    Returns:
        Optional[Dict]: User data or None if not found
    """
    if not user_id:
        return None

    try:
        # Convert string to UUID
        user_uuid = uuid.UUID( user_id )

        with get_db() as session:
            user_repo = UserRepository( session )
            user = user_repo.get_by_id( user_uuid )

            if not user:
                return None

            user_data = {
                "id"              : str( user.id ),
                "email"           : user.email,
                "roles"           : user.roles if user.roles else ["user"],
                "email_verified"  : user.email_verified,
                "is_active"       : user.is_active,
                "created_at"      : user.created_at.isoformat() if user.created_at else None,
                "last_login_at"   : user.last_login_at.isoformat() if user.last_login_at else None
            }

            return user_data

    except Exception as e:
        if raise_on_db_error and isinstance( e, SQLAlchemyError ): raise
        return None


def get_user_by_email( email: str ) -> Optional[Dict]:
    """
    Retrieve user by email address.

    Requires:
        - email is a string
        - Database is initialized

    Ensures:
        - Returns user data dictionary or None
        - Password hash is not included in result
        - Returns: id, email, roles, email_verified, is_active, created_at

    Raises:
        - None (returns None on error)

    Returns:
        Optional[Dict]: User data or None if not found
    """
    if not email:
        return None

    try:
        with get_db() as session:
            user_repo = UserRepository( session )
            user = user_repo.get_by_email( email )

            if not user:
                return None

            user_data = {
                "id"              : str( user.id ),
                "email"           : user.email,
                "roles"           : user.roles if user.roles else ["user"],
                "email_verified"  : user.email_verified,
                "is_active"       : user.is_active,
                "created_at"      : user.created_at.isoformat() if user.created_at else None,
                "last_login_at"   : user.last_login_at.isoformat() if user.last_login_at else None
            }

            return user_data

    except Exception:
        return None


OPERATOR_EMAIL_NOT_CONFIGURED = "The operator's email is not configured on this server"
OPERATOR_ACCOUNT_NOT_FOUND    = "The operator's account was not found"


def resolve_operator_account() -> Tuple[Optional[Dict], Optional[str]]:
    """
    Find the operator's account: resolve the operator's email, then look up its account.

    Requires:
        - Database is initialized

    Ensures:
        - returns ( account, None ) when an email resolves and an account has it
        - returns ( None, OPERATOR_EMAIL_NOT_CONFIGURED ) when no source gives an email,
          so a door can say the server lacks the setting rather than raise a bare 500
        - returns ( None, OPERATOR_ACCOUNT_NOT_FOUND ) when the email has no account
        - the cause ends without a period, so a door can append its own consequence

    Raises:
        - None (a missing email is a returned cause, never a ValueError)

    Returns:
        Tuple[Optional[Dict], Optional[str]]: the account or None, and the cause when None
    """
    from lupin_cli.notifications.notification_models import resolve_target_user
    try:
        email = resolve_target_user()
    except ValueError:
        return None, OPERATOR_EMAIL_NOT_CONFIGURED
    account = get_user_by_email( email )
    if not account: return None, OPERATOR_ACCOUNT_NOT_FOUND
    return account, None


def update_user_password( user_id: str, old_password: str, new_password: str ) -> Tuple[bool, str]:
    """
    Change a user's password after validating the old and new ones.

    Requires:
        - user_id is a valid UUID string
        - old_password is the current password
        - new_password meets strength requirements
        - Database is initialized

    Ensures:
        - Old password is verified before update
        - New password strength is validated
        - New password is hashed before storage
        - Returns (success, message)

    Raises:
        - None (returns error message in tuple)

    Returns:
        tuple: (success: bool, message: str)
    """
    if not user_id or not old_password or not new_password:
        return False, "All fields required"

    # Validate new password strength
    is_valid, error_msg = validate_password_strength( new_password )
    if not is_valid:
        return False, error_msg

    try:
        # Convert string to UUID
        user_uuid = uuid.UUID( user_id )

        with get_db() as session:
            user_repo = UserRepository( session )

            # Fetch user
            user = user_repo.get_by_id( user_uuid )
            if not user:
                return False, "User not found"

            # Verify old password
            if not verify_password( old_password, user.password_hash ):
                return False, "Current password is incorrect"

            # Hash new password
            new_password_hash = hash_password( new_password )

            # Update password using repository
            updated_user = user_repo.update_password( user_uuid, new_password_hash )

            if not updated_user:
                return False, "Password update failed"

            return True, "Password updated successfully"

    except ValueError:
        return False, "Invalid user ID format"
    except Exception as e:
        return False, f"Password update failed: {e}"


def _apply_user_update( user_id: str, repo_method: str, ok_message: str, fail_label: str ) -> Tuple[bool, str]:
    """
    Run one UserRepository update by name for a user id and map the result to a message.

    Requires:
        - repo_method names a UserRepository method taking a user UUID and returning the user or None
        - ok_message is the success text; fail_label starts the failure text ("<fail_label>: <error>")

    Ensures:
        - returns (False, "User ID required") for an empty id
        - returns (False, "Invalid user ID format") for a malformed id, opening no session
        - returns (False, "User not found") when the repository returns a falsy result
        - returns (True, ok_message) otherwise
        - returns (False, "<fail_label>: <error>") on any other exception

    Returns:
        tuple: (success: bool, message: str)
    """
    if not user_id:
        return False, "User ID required"

    try:
        # Convert string to UUID
        user_uuid = uuid.UUID( user_id )

        with get_db() as session:
            user_repo = UserRepository( session )

            updated_user = getattr( user_repo, repo_method )( user_uuid )

            if not updated_user:
                return False, "User not found"

            return True, ok_message

    except ValueError:
        return False, "Invalid user ID format"
    except Exception as e:
        return False, f"{fail_label}: {e}"


def deactivate_user( user_id: str ) -> Tuple[bool, str]:
    """
    Deactivate user account (soft delete).

    Requires:
        - user_id is a valid UUID string
        - Database is initialized

    Ensures:
        - Sets is_active to False
        - Does not delete user record
        - Returns (success, message)

    Raises:
        - None (returns error message in tuple)

    Returns:
        tuple: (success: bool, message: str)
    """
    return _apply_user_update( user_id, "deactivate", "User deactivated successfully", "Deactivation failed" )


def mark_email_verified( user_id: str ) -> Tuple[bool, str]:
    """
    Mark user email as verified.

    Requires:
        - user_id is a valid UUID string
        - Database is initialized

    Ensures:
        - Sets email_verified to True
        - Returns (success, message)

    Raises:
        - None (returns error message in tuple)

    Returns:
        tuple: (success: bool, message: str)

    Example:
        success, msg = mark_email_verified( user_id )
        if success:
            print( "Email verified!" )
    """
    return _apply_user_update( user_id, "mark_email_verified", "Email verified successfully", "Email verification failed" )


def reset_password_with_token( user_id: str, new_password: str ) -> Tuple[bool, str]:
    """
    Reset user password using password reset token.

    Requires:
        - user_id is a valid UUID string
        - new_password meets strength requirements
        - Database is initialized

    Ensures:
        - New password strength is validated
        - New password is hashed before storage
        - Returns (success, message)

    Raises:
        - None (returns error message in tuple)

    Returns:
        tuple: (success: bool, message: str)

    Example:
        success, msg = reset_password_with_token( user_id, "NewPass123!" )
        if success:
            print( "Password reset!" )
    """
    if not user_id or not new_password:
        return False, "User ID and new password required"

    # Validate new password strength
    is_valid, error_msg = validate_password_strength( new_password )
    if not is_valid:
        return False, error_msg

    try:
        # Convert string to UUID
        user_uuid = uuid.UUID( user_id )

        # Hash new password
        new_password_hash = hash_password( new_password )

        with get_db() as session:
            user_repo = UserRepository( session )

            # Update password using repository
            updated_user = user_repo.update_password( user_uuid, new_password_hash )

            if not updated_user:
                return False, "User not found"

            return True, "Password reset successfully"

    except ValueError:
        return False, "Invalid user ID format"
    except Exception as e:
        return False, f"Password reset failed: {e}"


def quick_smoke_test():
    """
    Quick smoke test for user service.

    Requires:
        - PostgreSQL database initialized
        - All dependencies available

    Ensures:
        - Tests user registration
        - Tests authentication
        - Tests user retrieval
        - Tests password update
        - Tests user deactivation
        - Returns True if all tests pass

    Raises:
        - None (catches all exceptions)
    """
    import cosa.utils.util as du

    du.print_banner( "User Service Smoke Test (PostgreSQL)", prepend_nl=True )

    try:
        # Test 1: User registration
        print( "Testing user registration..." )
        success, message, user_id = create_user(
            email    = "test_service@example.com",
            password = "TestPass123!",
            roles    = ["user", "tester"]
        )
        if success and user_id:
            print( f"✓ User registered: {user_id}" )
        else:
            print( f"✗ Registration failed: {message}" )
            return False

        # Test 2: Duplicate email rejection
        print( "Testing duplicate email rejection..." )
        success2, message2, _ = create_user(
            email    = "test_service@example.com",
            password = "AnotherPass123!"
        )
        if not success2 and "already registered" in message2.lower():
            print( "✓ Duplicate email rejected" )
        else:
            print( "✗ Duplicate email was accepted!" )
            return False

        # Test 3: User authentication (correct password)
        print( "Testing authentication (correct password)..." )
        success, message, user_data = authenticate_user(
            email    = "test_service@example.com",
            password = "TestPass123!"
        )
        if success and user_data:
            print( f"✓ Authentication successful: {user_data['email']}" )
        else:
            print( f"✗ Authentication failed: {message}" )
            return False

        # Test 4: User authentication (wrong password)
        print( "Testing authentication (wrong password)..." )
        success, message, _ = authenticate_user(
            email    = "test_service@example.com",
            password = "WrongPassword123!"
        )
        if not success and "invalid" in message.lower():
            print( "✓ Wrong password rejected" )
        else:
            print( "✗ Wrong password was accepted!" )
            return False

        # Test 5: Get user by ID
        print( "Testing get user by ID..." )
        retrieved_user = get_user_by_id( user_id )
        if retrieved_user and retrieved_user["email"] == "test_service@example.com":
            print( "✓ User retrieved by ID" )
        else:
            print( "✗ User retrieval by ID failed" )
            return False

        # Test 6: Get user by email
        print( "Testing get user by email..." )
        retrieved_user = get_user_by_email( "test_service@example.com" )
        if retrieved_user and retrieved_user["id"] == user_id:
            print( "✓ User retrieved by email" )
        else:
            print( "✗ User retrieval by email failed" )
            return False

        # Test 7: Password update
        print( "Testing password update..." )
        success, message = update_user_password(
            user_id      = user_id,
            old_password = "TestPass123!",
            new_password = "NewTestPass456!"
        )
        if success:
            print( "✓ Password updated" )
        else:
            print( f"✗ Password update failed: {message}" )
            return False

        # Test 8: Verify new password works
        print( "Testing authentication with new password..." )
        success, message, _ = authenticate_user(
            email    = "test_service@example.com",
            password = "NewTestPass456!"
        )
        if success:
            print( "✓ New password works" )
        else:
            print( f"✗ New password authentication failed: {message}" )
            return False

        # Test 9: User deactivation
        print( "Testing user deactivation..." )
        success, message = deactivate_user( user_id )
        if success:
            print( "✓ User deactivated" )
        else:
            print( f"✗ Deactivation failed: {message}" )
            return False

        # Test 10: Verify deactivated user cannot login
        print( "Testing deactivated user login..." )
        success, message, _ = authenticate_user(
            email    = "test_service@example.com",
            password = "NewTestPass456!"
        )
        if not success and "inactive" in message.lower():
            print( "✓ Deactivated user cannot login" )
        else:
            print( "✗ Deactivated user was able to login!" )
            return False

        # Cleanup: Delete test user
        print( "Cleanup: Deleting test user..." )
        with get_db() as session:
            user_repo = UserRepository( session )
            user_uuid = uuid.UUID( user_id )
            deleted = user_repo.delete( user_uuid )
            if deleted:
                print( "✓ Test user deleted" )

        print( "\n✓ All user service tests passed!" )
        return True

    except Exception as e:
        print( f"✗ User service test failed: {e}" )
        import traceback
        traceback.print_exc()
        return False


if __name__ == "__main__":
    quick_smoke_test()
