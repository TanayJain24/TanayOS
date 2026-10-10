// Runs inline in <head> before first paint. Once per browser session (sessionStorage), and only when effects are on
// and the OS doesn't ask for reduced motion, it marks <html data-booting="1"> so the shell starts hidden and the
// boot sequence (components/shell/boot-sequence.tsx) can play. A safety timer clears it if the app never hydrates.
export const BOOT_KEY = "tanayos.booted";
export const BOOT_ATTR = "data-booting";

export const BOOT_SCRIPT = `(function(){try{
var d=document.documentElement;
if(location.pathname.indexOf("/launch")===0)return;
if(sessionStorage.getItem("${BOOT_KEY}"))return;
sessionStorage.setItem("${BOOT_KEY}","1");
var lvl="full";try{var v=JSON.parse(localStorage.getItem("tanayos.effects.v1")||"{}");if(v&&v.level)lvl=v.level}catch(e){}
if(lvl==="off")return;
if(window.matchMedia&&matchMedia("(prefers-reduced-motion: reduce)").matches)return;
d.setAttribute("${BOOT_ATTR}","1");
setTimeout(function(){d.removeAttribute("${BOOT_ATTR}")},3000);
}catch(e){}})();`;
