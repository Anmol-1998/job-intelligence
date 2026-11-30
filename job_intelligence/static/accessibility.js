document.addEventListener('DOMContentLoaded',function(){
  let sequence=0;
  document.querySelectorAll('input:not([type="hidden"]),select,textarea').forEach(function(control){
    if(!control.id) control.id='field-'+(++sequence);
    const previous=control.previousElementSibling;
    if(previous&&previous.tagName==='LABEL'&&!previous.htmlFor) previous.htmlFor=control.id;
    const labelled=document.querySelector('label[for="'+CSS.escape(control.id)+'"]');
    if(!labelled&&!control.hasAttribute('aria-label')&&!control.hasAttribute('aria-labelledby')){
      const fallback=control.getAttribute('placeholder')||control.getAttribute('name')||'Form field';
      control.setAttribute('aria-label',fallback.replaceAll('_',' '));
    }
  });
  document.querySelectorAll('a[target="_blank"]').forEach(function(link){
    if(!link.getAttribute('aria-label')) link.setAttribute('aria-label',(link.textContent.trim()||'External link')+' (opens in a new tab)');
  });
});
