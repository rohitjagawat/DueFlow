const form=document.querySelector("form"), error=form.querySelector("[role=alert]");
let signup=false;
form.querySelector(".link-button").onclick=function(){
  signup=!signup;
  form.elements.business.parentElement.hidden=!signup;
  form.elements.business.required=signup;
  form.elements.password.autocomplete=signup?"new-password":"current-password";
  form.querySelector("h2").textContent=form.querySelector(".primary").textContent=signup?"Create business account":"Sign in";
  this.textContent=signup?"Already registered? Sign in":"Create business account";
  error.textContent="";
};
form.onsubmit=async e=>{
  e.preventDefault();
  const submit=form.querySelector(".primary");
  submit.disabled=true;
  try{
    const response=await fetch(signup?"/auth/signup":"/auth/login",{
      method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(Object.fromEntries(new FormData(form)))});
    if(response.ok){location.replace("/");return}
    const {detail}=await response.json();
    error.textContent=typeof detail==="string"?detail:"Check the business name, username and password.";
  }catch{error.textContent="Unable to reach DueFlow."}
  finally{submit.disabled=false}
};
