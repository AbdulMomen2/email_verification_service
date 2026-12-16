// Unfinished lookups: poll quickly at first (the mail server is just slow), then once a
// minute (it asked us to come back later).
export const pollDelay = tries => (tries < 20 ? 3000 : 60000);
