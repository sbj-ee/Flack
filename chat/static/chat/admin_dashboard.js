// Admin dashboard behavior (moved from an inline script for CSP).

            function openUserModal(element) {
                const d = element.dataset;

                // Set text
                // Set Hidden ID
                document.getElementById('modalUserId').value = d.userid;

                // Set text/inputs
                document.getElementById('modalUsername').textContent = d.username;
                document.getElementById('modalUsernameInput').value = d.username;
                document.getElementById('modalEmailInput').value = d.email;

                // Set Selects - safely handle potential mismatch
                if (d.active) document.getElementById('modalActiveInput').value = d.active.toLowerCase();
                if (d.staff) document.getElementById('modalStaffInput').value = d.staff.toLowerCase();
                if (d.su) document.getElementById('modalSuInput').value = d.su.toLowerCase();
                document.getElementById('modalOverrideInput').value = (d.override === 'true') ? 'true' : 'false';
                document.getElementById('modalBirthdayInput').value = d.birthDate || '';

                // Avatar initial
                document.getElementById('modalAvatar').textContent = d.username.charAt(0).toUpperCase();

                // Read-only info
                // Joined / last login arrive as ISO-8601 UTC; show local time.
                const fmtLocal = (v) => (v && v !== 'Never' && window.formatLocalTimestamp)
                    ? window.formatLocalTimestamp(v, 'datetime').text : v;
                document.getElementById('detailJoined').textContent = fmtLocal(d.joined);
                document.getElementById('detailLogin').textContent = fmtLocal(d.lastLogin);
                document.getElementById('detailGender').textContent = d.gender;
                document.getElementById('detailStatus').textContent = d.status;
                document.getElementById('detailGroups').textContent = d.groups || 'None';

                // Role Logic
                const roleDiv = document.getElementById('modalRole');
                roleDiv.innerHTML = ''; // Clear
                if (d.su === 'True') {
                    roleDiv.innerHTML += '<span class="user-role-badge" style="background:var(--pinned-color); color:#000;">Admin</span> ';
                } else if (d.staff === 'True') {
                    roleDiv.innerHTML += '<span class="user-role-badge">Staff</span> ';
                } else {
                    roleDiv.innerHTML += '<span class="user-role-badge">Member</span> ';
                }

                // Status Color
                const statusEl = document.getElementById('detailStatus');
                if (d.status === 'Online') {
                    statusEl.style.color = 'var(--online-color)';
                } else {
                    statusEl.style.color = 'var(--text-muted)';
                }

                document.getElementById('userInfoModal').classList.add('active');
            }

            function closeModal() {
                document.getElementById('userInfoModal').classList.remove('active');
            }

            // Close on background click
            document.getElementById('userInfoModal').addEventListener('click', function (e) {
                if (e.target === this) closeModal();
            });
            // Close on Escape
            // Close on Escape
            document.addEventListener('keydown', function (e) {
                if (e.key === 'Escape') {
                    closeModal();
                }
            });


        