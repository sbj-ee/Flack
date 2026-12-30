// Profile settings page behavior (moved from inline scripts for CSP).

            function selectPreset(name) {
                // Set hidden input
                document.getElementsByName('avatar_preset')[0].value = name;

                // Clear file input
                document.getElementsByName('avatar')[0].value = '';

                // Visual feedback
                document.querySelectorAll('.avatar-option').forEach(el => {
                    if (el.dataset.value === name) {
                        el.style.borderColor = 'var(--primary-color)';
                        el.style.backgroundColor = 'color-mix(in srgb, var(--primary-color) 12%, transparent)';
                    } else {
                        el.style.borderColor = 'transparent';
                        el.style.backgroundColor = 'transparent';
                    }
                });
            }

            function clearAvatarSelection() {
                document.getElementsByName('avatar_preset')[0].value = '';
                document.getElementsByName('avatar')[0].value = '';
                document.querySelectorAll('.avatar-option').forEach(el => {
                    el.style.borderColor = 'transparent';
                    el.style.backgroundColor = 'transparent';
                });
            }

            // On load, highlight active preset if any
            document.addEventListener('DOMContentLoaded', () => {
                const currentPreset = document.getElementsByName('avatar_preset')[0].value;
                if (currentPreset) {
                    selectPreset(currentPreset);
                }
            });

            // If file input changes, clear preset
            document.getElementsByName('avatar')[0].addEventListener('change', function () {
                if (this.value) {
                    document.getElementsByName('avatar_preset')[0].value = '';
                    document.querySelectorAll('.avatar-option').forEach(el => {
                        el.style.borderColor = 'transparent';
                        el.style.backgroundColor = 'transparent';
                    });
                }
            });
        

            // Sound preference lives in localStorage (per-device), managed by
            // window.flackNotify in global.js.
            (function () {
                var box = document.getElementById('sound-toggle');
                if (!box || !window.flackNotify) return;
                box.checked = window.flackNotify.soundEnabled();
                box.addEventListener('change', function () {
                    window.flackNotify.setSound(box.checked);
                    if (box.checked) window.flackNotify.play();  // preview
                });
            })();
        

            document.addEventListener('DOMContentLoaded', () => {
                document.querySelectorAll('.theme-option').forEach(option => {
                    option.addEventListener('click', () => {
                        document.querySelectorAll('.theme-option').forEach(o => o.classList.remove('theme-selected'));
                        option.classList.add('theme-selected');
                        option.querySelector('input[type="radio"]').checked = true;
                        // Live preview before saving.
                        document.documentElement.setAttribute('data-theme', option.dataset.themeValue);
                    });
                });
            });
        

            document.addEventListener('DOMContentLoaded', () => {
                const pickerBtn = document.getElementById('emoji-picker-btn');
                const pickerContainer = document.getElementById('emoji-picker-container');
                const emojiInput = document.getElementById('status-emoji-input');
                const picker = document.querySelector('emoji-picker');

                pickerBtn.addEventListener('click', (e) => {
                    e.stopPropagation();
                    pickerContainer.style.display = pickerContainer.style.display === 'none' ? 'block' : 'none';
                });

                // Close picker when clicking outside
                document.addEventListener('click', (e) => {
                    if (!pickerContainer.contains(e.target) && e.target !== pickerBtn) {
                        pickerContainer.style.display = 'none';
                    }
                });

                picker.addEventListener('emoji-click', event => {
                    const emoji = event.detail.unicode;
                    pickerBtn.innerText = emoji;
                    emojiInput.value = emoji;
                    pickerContainer.style.display = 'none';
                });
            });
        