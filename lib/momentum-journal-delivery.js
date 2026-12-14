'use strict';
const REPO = 'https://api.github.com/repos/tartkennet/MomentumCloud';
const ROOT = 'https://raw.githubusercontent.com/tartkennet/MomentumCloud/';
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

async function getJSON(url, kind) {
  let failure;
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const headers = {'cache-control':'no-cache','user-agent':'MomentumCloud-owner-journal'};
      // An optional existing server-only GitHub credential is never sent to raw URLs.
      if (url.startsWith(REPO + '/') && process.env.MOMENTUM2_GITHUB_READ_TOKEN)
        headers.authorization = 'Bearer ' + process.env.MOMENTUM2_GITHUB_READ_TOKEN;
      const response = await fetch(url, {signal:AbortSignal.timeout(4500),headers,cache:'no-store'});
      if (!response.ok) {
        failure = new Error(kind+'_HTTP_'+response.status);
        if (![404,408,429,500,502,503,504].includes(response.status)) throw failure;
      } else return await response.json();
    } catch(e) {
      if (e === failure) throw e;
      failure = new Error(kind+'_NETWORK_OR_JSON');
    }
    if (attempt<2) await pause(200*(attempt+1));
  }
  throw failure;
}

async function journalAtHead(branch, envelopePath, manifestPath) {
  // Resolve the live branch, never use a previously cached journal or initial snapshot.
  const stamp = '?at='+Date.now();
  let sha;
  try {
    const head = await getJSON(REPO+'/git/ref/heads/'+branch+stamp,'CURRENT_REF');
    sha = head?.object?.sha;
    if (!/^[a-f0-9]{40}$/.test(sha||'')) throw Error('INVALID_CURRENT_REF');
  } catch (first) {
    const head = await getJSON(REPO+'/branches/'+branch+stamp,'CURRENT_BRANCH');
    sha = head?.commit?.sha;
    if (!/^[a-f0-9]{40}$/.test(sha||'')) throw Error('INVALID_CURRENT_REF');
  }
  const [envelope,manifest] = await Promise.all([
    getJSON(ROOT+sha+'/'+envelopePath,'JOURNAL'),
    getJSON(ROOT+sha+'/'+manifestPath,'MANIFEST')
  ]);
  return {sha,envelope,manifest};
}

// Only known non-secret error codes are exposed. Decryption exceptions can contain data.
function reason(error) {
  const s = error?.message || '';
  return /^(?:(?:CURRENT_REF|CURRENT_BRANCH|JOURNAL|MANIFEST)_(?:HTTP_[0-9]{3}|NETWORK_OR_JSON)|INVALID_CURRENT_REF|JOURNAL_MANIFEST_MISMATCH)$/.test(s)
    ? s : 'JOURNAL_VALIDATION_FAILED';
}
module.exports={journalAtHead,reason};
