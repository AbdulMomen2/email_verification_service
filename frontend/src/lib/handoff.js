// Carries pasted rows or a file from one page to the new-list page.
let held = null;
export const handOff = value => { held = value; };
export const takeHandOff = () => {
  const value = held;
  held = null;
  return value;
};
