'use strict';
const REPO = 'https://api.github.com/repos/tartkennet/MomentumCloud';
const ROOT = 'https://raw.githubusercontent.com/tartkennet/MomentumCloud/';
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

async function getJSON(url, kind, raw=false) {
  let failure;
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const headers = {'cache-control':'no-cache','user-agent':'MomentumCloud-owner-journal'};
      if(raw)headers.accept='application/vnd.github.raw+json';
      // An optional existing server-only GitHub credential is never sent to raw URLs.
      if (url.startsWith(REPO + '/') && process.env.MOMENTUM2_GITHUB_READ_TOKEN)
        headers.authorization = 'Bearer ' + process.env.MOMENTUM2_GITHUB_READ_TOKEN;
      const response = await fetch(url, {signal:AbortSignal.timeout(4500),headers,cache:'no-store'});
      if (!response.ok) {
        failure = new Error(kind+'_HTTP_'+response.status);
        if (![404,408,429,500,502,503,504].includes(response.status)) throw failure;
        // Honor provider throttling instead of rapidly retrying a long requested wait.
        if(response.status===429){
          const seconds=Number(response.headers?.get('retry-after'));
          if(Number.isFinite(seconds)&&seconds>2)throw failure;
          if(seconds>0)await pause(seconds*1000);
        }
      } else return await response.json();
    } catch(e) {
      if (e === failure) throw e;
      failure = new Error(kind+'_NETWORK_OR_JSON');
    }
    if (attempt<2) await pause(400*(attempt+1));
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
  async function exact(path,kind){
    try{return await getJSON(ROOT+sha+'/'+path,kind);}
    catch(e){
      // Independent, documented contents endpoint for the *same* immutable commit.
      // Never try a previous journal, nor fallback after explicit access denial.
      if(/_HTTP_(401|403|429)$/.test(e.message))throw e;
      return getJSON(REPO+'/contents/'+path+'?ref='+sha,kind,true);
    }
  }
  const [envelope,manifest] = await Promise.all([exact(envelopePath,'JOURNAL'),exact(manifestPath,'MANIFEST')]);
  return {sha,envelope,manifest};
}

// Only known non-secret error codes are exposed. Decryption exceptions can contain data.
function reason(error) {
  const s = error?.message || '';
  return /^(?:(?:CURRENT_REF|CURRENT_BRANCH|JOURNAL|MANIFEST)_(?:HTTP_[0-9]{3}|NETWORK_OR_JSON)|INVALID_CURRENT_REF|JOURNAL_MANIFEST_MISMATCH)$/.test(s)
    ? s : 'JOURNAL_VALIDATION_FAILED';
}
module.exports={journalAtHead,reason};
