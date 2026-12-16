// Minimal RFC 4180 reader for previews in the browser. The server re-parses the full file.

export function parseCsvPreview(text, maxRows = 6) {
  const rows = [];
  let row = [];
  let field = "";
  let quoted = false;
  const source = text.replace(/^﻿/, "");
  for (let i = 0; i < source.length && rows.length <= maxRows; i += 1) {
    const char = source[i];
    if (quoted) {
      if (char === '"' && source[i + 1] === '"') {
        field += '"';
        i += 1;
      } else if (char === '"') quoted = false;
      else field += char;
    } else if (char === '"') quoted = true;
    else if (char === ",") {
      row.push(field);
      field = "";
    } else if (char === "\n" || char === "\r") {
      if (char === "\r" && source[i + 1] === "\n") i += 1;
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else field += char;
  }
  if ((field || row.length) && rows.length <= maxRows) {
    row.push(field);
    rows.push(row);
  }
  const [header = [], ...sample] = rows;
  return { header: header.map(name => name.trim()), rows: sample };
}

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

// Prefer a header that says "email"; otherwise pick the column whose sample looks like emails.
export function guessEmailColumn(header, rows) {
  const named = header.find(name => /e-?mail/i.test(name));
  if (named) return named;
  let best = "";
  let bestScore = 0;
  header.forEach((name, index) => {
    const score = rows.filter(row => EMAIL.test((row[index] || "").trim())).length;
    if (score > bestScore) {
      best = name;
      bestScore = score;
    }
  });
  return best;
}

export function countLines(text) {
  let lines = 0;
  for (let i = 0; i < text.length; i += 1) if (text.charCodeAt(i) === 10) lines += 1;
  return text.endsWith("\n") ? lines : lines + 1;
}
