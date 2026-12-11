"""Verify a Google ID token and print only the owner subject for provisioning."""

from getpass import getpass

from google.auth.exceptions import GoogleAuthError

from backend.services.admin_auth import verified_claims


def main() -> None:
    client_id = input("Google OAuth client ID used to obtain the ID token: ").strip()
    expected = input("Expected owner email: ").strip().lower()
    token = getpass("Paste the Google ID token (input hidden): ").strip()
    if not client_id or not expected or not token:
        raise SystemExit("Enter a client ID, expected email and ID token.")
    try:
        claims = verified_claims(token, client_id)
    except (GoogleAuthError, ValueError):
        raise SystemExit("Google identity could not be verified.") from None
    subject = claims.get("sub")
    email = claims.get("email")
    if (
        not isinstance(subject, str) or not subject
        or not isinstance(email, str) or email.strip().lower() != expected
        or claims.get("email_verified") is not True
        or claims.get("azp", client_id) != client_id
    ):
        raise SystemExit("The verified Google account did not match the expected owner.")
    print(f"ADMIN_OWNER_GOOGLE_SUB={subject}")


if __name__ == "__main__":
    main()
