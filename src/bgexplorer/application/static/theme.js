/* Light/dark colour mode. The choice is kept in localStorage and put on <html>
 * as data-bs-theme (Bootstrap 5.3 colour modes) while the page is still loading,
 * since this file is loaded in <head>. The button is on the profile page
 * (#theme-toggle); plots read the mode when they are drawn
 */
(function(){
    "use strict";
    const KEY = 'bgx-theme', root = document.documentElement;
    const current = () => root.getAttribute('data-bs-theme');

    function apply(theme){
        root.setAttribute('data-bs-theme', theme);
        const button = document.getElementById('theme-toggle');
        if(button)
            button.textContent = theme === 'dark' ? 'Light mode' : 'Dark mode';
    }

    let saved = 'light';
    try { saved = localStorage.getItem(KEY) === 'dark' ? 'dark' : 'light'; }
    catch(e) { /* storage is disabled: light, and the choice is not kept */ }
    apply(saved);

    document.addEventListener('DOMContentLoaded', () => {
        const button = document.getElementById('theme-toggle');
        if(!button)
            return;
        apply(current());
        button.addEventListener('click', () => {
            const theme = current() === 'dark' ? 'light' : 'dark';
            try { localStorage.setItem(KEY, theme); } catch(e) { /* not kept */ }
            apply(theme);
        });
    });
})();
