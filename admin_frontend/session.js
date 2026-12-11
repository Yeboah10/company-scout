const statusMessage = document.querySelector('#status');
const signOut = document.querySelector('#sign-out');

async function showSession() {
    try {
        const response = await fetch('/admin/api/v1/session');
        if (response.status === 401) {
            window.location.replace('/admin/login');
            return;
        }
        if (!response.ok) throw new Error();
        const session = await response.json();
        statusMessage.textContent = 'Signed in as ' + session.email;
        signOut.disabled = false;
        signOut.addEventListener('click', async () => {
            signOut.disabled = true;
            try {
                const logout = await fetch('/admin/api/v1/logout', {
                    method: 'POST',
                    headers: { 'X-CSRF-Token': session.csrf_token },
                });
                if (!logout.ok && logout.status !== 401) throw new Error();
                window.location.replace('/admin/login');
            } catch {
                statusMessage.textContent = 'Could not sign out. Please try again.';
                signOut.disabled = false;
            }
        });
    } catch {
        statusMessage.textContent = 'Could not check your sign-in. Reload to try again.';
    }
}

showSession();
