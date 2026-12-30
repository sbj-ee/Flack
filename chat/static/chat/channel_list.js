// Channel list page behavior (moved from an inline script for CSP).

    // Open the "New Message" modal, reset its search filter and focus the box.
    function openDmModal() {
        const modal = document.getElementById('dm-modal');
        if (!modal) return;
        modal.style.display = 'block';
        const search = document.getElementById('dm-search');
        if (search) {
            search.value = '';
            filterDmUsers('');
            setTimeout(() => search.focus(), 50);
        }
    }

    // Show only DM users whose username contains the term.
    function filterDmUsers(term) {
        term = (term || '').toLowerCase().trim();
        let visible = 0;
        document.querySelectorAll('.dm-user-row').forEach(row => {
            const name = row.getAttribute('data-username') || '';
            const show = name.includes(term);
            row.style.display = show ? '' : 'none';
            if (show) visible++;
        });
        const noRes = document.getElementById('dm-no-results');
        if (noRes) noRes.style.display = visible === 0 ? 'block' : 'none';
    }

    document.addEventListener('DOMContentLoaded', function () {
        const dmSearch = document.getElementById('dm-search');
        if (dmSearch) {
            dmSearch.addEventListener('input', e => filterDmUsers(e.target.value));
        }

        const searchInput = document.getElementById('sidebar-search-input');
        if (searchInput) {
            searchInput.addEventListener('input', function (e) {
                const term = e.target.value.toLowerCase();
                const items = document.querySelectorAll('.nav-item');

                items.forEach(item => {
                    const name = item.getAttribute('data-name');
                    if (name.includes(term)) {
                        item.style.display = '';
                    } else {
                        item.style.display = 'none';
                    }
                });
            });
        }
    });
