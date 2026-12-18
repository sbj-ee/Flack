// Copy the newly created API token to the clipboard (shown once).
(function () {
  'use strict';
  var button = document.getElementById('copy-token');
  var field = document.getElementById('new-token-value');
  if (!button || !field) return;
  button.addEventListener('click', function () {
    field.select();
    function done() { button.textContent = 'Copied'; }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(field.value).then(done, function () {
        document.execCommand('copy');
        done();
      });
    } else {
      document.execCommand('copy');
      done();
    }
  });
})();
