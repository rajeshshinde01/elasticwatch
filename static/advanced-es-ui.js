const safeValue=value=>String(value??'').replace(/[&<>'"]/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[char]));

document.querySelectorAll('[data-advanced]').forEach(button=>button.onclick=async()=>{
  document.querySelectorAll('[data-advanced]').forEach(item=>item.classList.toggle('active',item===button));
  const output=document.querySelector('#advanced-output');
  output.textContent='Collecting '+button.textContent+' telemetry…';
  try {
    const response=await fetch('/api/elasticsearch/'+button.dataset.advanced);
    const rows=await response.json();
    if(!response.ok)throw Error(rows.detail||'Request failed');
    const columns=Object.keys(rows[0]||{});
    output.innerHTML='<div class="api-title">'+safeValue(button.textContent)+'<small>'+rows.length+' result(s)</small></div><div class="api-table"><table><thead><tr>'+columns.map(column=>'<th>'+safeValue(column.replaceAll('_',' '))+'</th>').join('')+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+columns.map(column=>'<td>'+safeValue(row[column])+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
  } catch(error) {
    output.textContent=error.message;
  }
});
