// Picks the best answer for a typed question by the words they share. Small words that
// appear in every question ("how", "what", "does") are ignored.
const STOP = new Set("about after also and any are ask can could does for from get have how into its just more much need not now one our out should tell than that the their them then there they this was way what when where which who why will with would you your".split(" "));

export function words(text) {
  return (text.toLowerCase().match(/[a-z0-9]+/g) || []).filter(word => word.length > 2 && !STOP.has(word));
}

export function bestMatch(questions, text) {
  const asked = words(text);
  if (!asked.length) return null;
  let best = null;
  let top = 0;
  for (const question of questions) {
    const known = new Set(words(`${question.q} ${question.keys}`));
    const hits = asked.filter(word => known.has(word) || [...known].some(k => k.length > 4 && (k.startsWith(word) || word.startsWith(k)))).length;
    if (hits > top) { top = hits; best = question; }
  }
  return best;
}
