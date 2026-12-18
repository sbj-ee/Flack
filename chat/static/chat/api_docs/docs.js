// Self-contained API docs: renders /api/openapi.json and lets you try requests.
// No external libraries or CDNs; all DOM is built with textContent.
(function () {
  'use strict';
  var METHODS = ['get', 'post', 'put', 'patch', 'delete'];

  function el(tag, attrs, text) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === 'class') node.className = attrs[k];
      else node.setAttribute(k, attrs[k]);
    });
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function refName(ref) { return ref.split('/').pop(); }

  function typeOf(schema) {
    if (!schema) return '';
    if (schema.$ref) return refName(schema.$ref);
    if (schema.allOf) return schema.allOf.map(typeOf).join(' & ');
    var t = Array.isArray(schema.type) ? schema.type.join(' | ') : (schema.type || '');
    if (t.indexOf('array') >= 0) t = 'array of ' + typeOf(schema.items);
    return t;
  }

  function resolve(schema, spec) {
    if (schema && schema.$ref) {
      var cur = spec;
      schema.$ref.replace(/^#\//, '').split('/').forEach(function (p) { cur = cur[p]; });
      return cur;
    }
    return schema;
  }

  function schemaTable(schema, spec) {
    schema = resolve(schema, spec);
    if (schema && schema.allOf) {
      var merged = { properties: {}, required: [] };
      schema.allOf.forEach(function (s) {
        s = resolve(s, spec);
        Object.keys(s.properties || {}).forEach(function (k) { merged.properties[k] = s.properties[k]; });
        merged.required = merged.required.concat(s.required || []);
      });
      schema = merged;
    }
    if (!schema || !schema.properties) return el('p', { 'class': 'muted' }, typeOf(schema));
    var table = el('table');
    var head = el('tr');
    ['Field', 'Type', 'Required', 'Description'].forEach(function (h) { head.appendChild(el('th', {}, h)); });
    table.appendChild(head);
    Object.keys(schema.properties).forEach(function (name) {
      var p = schema.properties[name];
      var tr = el('tr');
      tr.appendChild(el('td', {}, name));
      tr.appendChild(el('td', {}, typeOf(p)));
      tr.appendChild(el('td', {}, (schema.required || []).indexOf(name) >= 0 ? 'yes' : ''));
      tr.appendChild(el('td', {}, p.description || ''));
      table.appendChild(tr);
    });
    return table;
  }

  function exampleFor(schema, spec) {
    schema = resolve(schema, spec);
    if (!schema || !schema.properties) return {};
    var out = {};
    Object.keys(schema.properties).forEach(function (k) {
      var p = schema.properties[k];
      if (p.examples && p.examples.length) out[k] = p.examples[0];
      else if (p.default !== undefined) out[k] = p.default;
      else if (p.type === 'integer') out[k] = 1;
      else if (p.type === 'string') out[k] = '';
    });
    return out;
  }

  function csrfToken() {
    var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }

  function securityText(op) {
    var sec = op.security;
    if (sec && sec.length === 0) return 'Public (no authentication required)';
    if (!sec) return 'Requires: bearerAuth or cookieAuth';
    return 'Requires: ' + sec.map(function (s) { return Object.keys(s).join(); }).join(' or ');
  }

  function renderOp(path, method, op, spec) {
    var box = el('section', { 'class': 'card op' });
    var h = el('h3');
    h.appendChild(el('span', { 'class': 'method m-' + method }, method.toUpperCase()));
    h.appendChild(document.createTextNode(' ' + path));
    box.appendChild(h);
    if (op.summary) box.appendChild(el('p', {}, op.summary));
    if (op.description) box.appendChild(el('p', { 'class': 'muted' }, op.description));
    box.appendChild(el('p', { 'class': 'muted' }, securityText(op)));

    var inputs = {};
    var params = op.parameters || [];
    if (params.length) {
      box.appendChild(el('h4', {}, 'Parameters'));
      params.forEach(function (p) {
        var label = el('label', {}, p.name + ' (' + p.in + (p.required ? ', required' : '') + ')' +
          (p.description ? ' - ' + p.description : ''));
        var input = el('input', { type: 'text' });
        label.appendChild(input);
        box.appendChild(label);
        inputs[p.name] = { input: input, where: p.in };
      });
    }
    var bodyArea = null;
    if (op.requestBody && op.requestBody.content && op.requestBody.content['application/json']) {
      box.appendChild(el('h4', {}, 'Request body (application/json)'));
      var schema = op.requestBody.content['application/json'].schema;
      box.appendChild(schemaTable(schema, spec));
      bodyArea = el('textarea', { rows: '5', 'aria-label': 'JSON request body' });
      bodyArea.value = JSON.stringify(exampleFor(schema, spec), null, 2);
      box.appendChild(bodyArea);
    }

    box.appendChild(el('h4', {}, 'Responses'));
    var rt = el('table');
    var rh = el('tr');
    ['Status', 'Description'].forEach(function (x) { rh.appendChild(el('th', {}, x)); });
    rt.appendChild(rh);
    Object.keys(op.responses || {}).forEach(function (code) {
      var r = op.responses[code];
      var tr = el('tr');
      tr.appendChild(el('td', {}, code));
      var desc = r.description || '';
      var content = r.content && r.content['application/json'];
      if (content && content.schema) desc += ' (' + typeOf(content.schema) + ')';
      tr.appendChild(el('td', {}, desc));
      rt.appendChild(tr);
    });
    box.appendChild(rt);

    var tryBtn = el('button', { type: 'button' }, 'Try it');
    var out = el('pre', { 'class': 'result' });
    box.appendChild(tryBtn);
    box.appendChild(out);
    tryBtn.addEventListener('click', function () {
      var url = path;
      var query = [];
      Object.keys(inputs).forEach(function (name) {
        var v = inputs[name].input.value;
        if (inputs[name].where === 'path') url = url.replace('{' + name + '}', encodeURIComponent(v || '0'));
        else if (inputs[name].where === 'query' && v !== '') query.push(encodeURIComponent(name) + '=' + encodeURIComponent(v));
      });
      if (query.length) url += '?' + query.join('&');
      var opts = { method: method.toUpperCase(), headers: {}, credentials: 'same-origin' };
      var token = document.getElementById('bearer').value.trim();
      if (token) opts.headers['Authorization'] = 'Bearer ' + token;
      else if (['POST', 'PUT', 'PATCH', 'DELETE'].indexOf(opts.method) >= 0) {
        opts.headers['X-CSRFToken'] = csrfToken();
      }
      if (bodyArea) {
        opts.headers['Content-Type'] = 'application/json';
        opts.body = bodyArea.value;
      }
      out.textContent = 'Sending…';
      fetch(url, opts).then(function (res) {
        return res.text().then(function (text) {
          var pretty = text;
          try { pretty = JSON.stringify(JSON.parse(text), null, 2); } catch (e) { /* not JSON */ }
          out.textContent = 'HTTP ' + res.status + ' ' + res.statusText + '\n' + pretty;
        });
      }).catch(function (e) { out.textContent = 'Request failed: ' + e; });
    });
    return box;
  }

  fetch('/api/openapi.json', { credentials: 'same-origin' }).then(function (r) { return r.json(); })
    .then(function (spec) {
      document.getElementById('meta').textContent =
        spec.info.title + ' · version ' + spec.info.version + ' · OpenAPI ' + spec.openapi;
      var dl = document.getElementById('schemes');
      var schemes = (spec.components && spec.components.securitySchemes) || {};
      Object.keys(schemes).forEach(function (name) {
        dl.appendChild(el('dt', {}, name));
        dl.appendChild(el('dd', {}, schemes[name].description || ''));
      });
      var root = document.getElementById('endpoints');
      Object.keys(spec.paths).forEach(function (path) {
        METHODS.forEach(function (m) {
          if (spec.paths[path][m]) root.appendChild(renderOp(path, m, spec.paths[path][m], spec));
        });
      });
      var schemas = document.getElementById('schemas');
      var defs = (spec.components && spec.components.schemas) || {};
      Object.keys(defs).forEach(function (name) {
        schemas.appendChild(el('h3', {}, name));
        schemas.appendChild(schemaTable(defs[name], spec));
      });
    })
    .catch(function (e) {
      document.getElementById('meta').textContent = 'Could not load the OpenAPI spec: ' + e;
    });

  document.getElementById('clear-bearer').addEventListener('click', function () {
    document.getElementById('bearer').value = '';
  });
})();
