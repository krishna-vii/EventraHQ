// One explicitly requested local AI connection check. Uses only a fictional brief.
import {writeFileSync,mkdirSync} from 'node:fs';
import {resolve} from 'node:path';
const root=resolve(import.meta.dirname,'..');
const origin='http://127.0.0.1:3000';
async function get(path){const response=await fetch(origin+'/api/v1'+path,{signal:AbortSignal.timeout(30000)});if(!response.ok)throw new Error(`${path}: HTTP ${response.status}`);return response.json();}
try{
 const [capabilities,catalogue]=await Promise.all([get('/capabilities'),get('/artists?page_size=8')]);
 console.log(JSON.stringify({accountsConfigured:capabilities.accounts.configured,mockData:capabilities.mock_data.enabled,sampleCatalogueCount:catalogue.total,returnedCards:catalogue.items.length,paymentsEnabled:capabilities.payments.configured}));
 const start=Date.now();
 const response=await fetch(origin+'/api/v1/assistant/chat',{method:'POST',headers:{'Content-Type':'application/json',Origin:origin},signal:AbortSignal.timeout(135000),body:JSON.stringify({messages:[{role:'user',content:'This is a fictional test event: a wedding in Bengaluru on 14 December 2026, from 19:00 to 22:00. Budget is 60000 rupees. Suggest suitable sample performers and explain that these are testing records.'}],city:'Bengaluru',max_price_paise:6000000})});
 const answer=await response.json();
 if(!response.ok)throw new Error(`AI request HTTP ${response.status}: ${answer.detail||'unavailable'}`);
 if(!answer.message||!Array.isArray(answer.artist_ids))throw new Error('Incomplete AI response.');
 const evidence={checkedAt:new Date().toISOString(),model:'qwen3.5:4b',host:'this laptop / loopback',elapsedMs:Date.now()-start,catalogueCount:catalogue.total,suggestedCards:answer.artist_ids.length,message:answer.message};
 mkdirSync(resolve(root,'.runtime'),{recursive:true});
 writeFileSync(resolve(root,'.runtime/local-planner-check.json'),JSON.stringify(evidence,null,2));
 console.log(JSON.stringify(evidence));
}catch(error){console.error(error.message);process.exitCode=1;}
