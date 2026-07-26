const nativeFetch=window.fetch.bind(window);
window.fetch=(input,init={})=>{
  const url=typeof input==='string'?input:input.url;
  const key=sessionStorage.getItem('elasticwatch-api-key');
  if(key&&url.startsWith('/api/')){
    const headers=new Headers(init.headers||{});
    headers.set('X-ElasticWatch-Key',key);
    return nativeFetch(input,{...init,headers});
  }
  return nativeFetch(input,init);
};

const refreshButton=document.querySelector('#refresh');
refreshButton.insertAdjacentHTML('beforebegin','<button id="api-key-control" class="secondary">API key: Not set</button>');
const apiKeyButton=document.querySelector('#api-key-control');
function updateApiKeyLabel(){apiKeyButton.textContent=sessionStorage.getItem('elasticwatch-api-key')?'API key: Set':'API key: Not set';}
apiKeyButton.onclick=()=>{const value=window.prompt('Paste the ElasticWatch dashboard API key. It will be kept only for this browser session.');if(value!==null){if(value.trim())sessionStorage.setItem('elasticwatch-api-key',value.trim());else sessionStorage.removeItem('elasticwatch-api-key');updateApiKeyLabel();document.querySelector('#refresh').click();}};
updateApiKeyLabel();
