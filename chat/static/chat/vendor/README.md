# Vendored front-end libraries

These were loaded from public CDNs (some unpinned) and are now served from
`'self'`, which lets the Content-Security-Policy block every third-party
script origin and keeps the app working on a tailnet without internet access.
Files are copied unmodified from the npm package tarballs, except that the
trailing `//# sourceMappingURL` comment was removed from `marked.umd.js` and
`purify.min.js` (the maps are not vendored).

| Library | Version | npm package | Files | License |
|---|---|---|---|---|
| marked | 18.4.2 | `marked` | `lib/marked.umd.js` | MIT |
| DOMPurify | 3.5.1 | `dompurify` | `dist/purify.min.js` | Apache-2.0 / MPL-2.0 |
| highlight.js | 11.9.0 | `@highlightjs/cdn-assets` | `highlight.min.js`, `styles/atom-one-dark.min.css` | BSD-3-Clause |
| emoji-picker-element | 1.30.2 | `emoji-picker-element` | `index.js`, `picker.js`, `database.js` | Apache-2.0 |
| emoji-picker-element-data | 1.9.0 | `emoji-picker-element-data` | `en/emojibase/data.json` | MIT (Emojibase data) |

The `<emoji-picker>` elements set `data-source` to the vendored
`data.json`; without it the picker would fetch emoji data from a CDN.

To upgrade: `npm pack <package>@<version>`, copy the same files into a new
versioned folder, update the template paths, and delete the old folder.

## Checksums (as committed)

Recompute with `openssl dgst -sha384 -binary FILE | openssl base64 -A`.

| File | SHA-384 |
|---|---|
| `dompurify-3.5.1/purify.min.js` | `sha384-uzouU23XtnNKix2L+chAGq8eKu6Is0esoTwu0pRShJ94vaGxikE7ZzjngfycEGNb` |
| `emoji-picker-element-1.30.2/database.js` | `sha384-AronXxVF7CKEa+fhPcF/7fyi4a4sWexJr9gHEQFlZ0KxadAmKCO9+gbFm6csyA1k` |
| `emoji-picker-element-1.30.2/index.js` | `sha384-K6agUzbeMc1GXMXkIluupxooxm0lI/miwK1KgDxZqBS19dXN9xTv3eEg8qOjpQ2q` |
| `emoji-picker-element-1.30.2/picker.js` | `sha384-T42U+zmRQmj0fgqHv11HiKsHlgP1nuTANz5iEZ/kdA5yV4Ww9abS7H/J1tbvJxbK` |
| `emoji-picker-element-data-1.9.0/en/emojibase/data.json` | `sha384-x8ODXdGEclmKJKEepPZ1O3McRlRfQyuNK/7gfUBGBYZOVaBvwkkpTTk2V0YP2xKQ` |
| `highlight-11.9.0/atom-one-dark.min.css` | `sha384-oaMLBGEzBOJx3UHwac0cVndtX5fxGQIfnAeFZ35RTgqPcYlbprH9o9PUV/F8Le07` |
| `highlight-11.9.0/highlight.min.js` | `sha384-F/bZzf7p3Joyp5psL90p/p89AZJsndkSoGwRpXcZhleCWhd8SnRuoYo4d0yirjJp` |
| `marked-18.4.2/marked.umd.js` | `sha384-ArpfvZs94Vw71rtqOFsmQa2nQuz+MSUV7PmMHR8OdnuriBNSresAJzCwQuNXykEn` |
