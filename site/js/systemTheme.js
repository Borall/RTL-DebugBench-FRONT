// Apply the system theme before the page is painted, and keep it in sync.
(function () {
    const scheme = window.matchMedia('(prefers-color-scheme: dark)');
    const root = document.documentElement;

    function applyTheme(event) {
        root.classList.toggle('dark-mode', event.matches);
        root.style.colorScheme = event.matches ? 'dark' : 'light';
    }

    applyTheme(scheme);
    scheme.addEventListener('change', applyTheme);
})();
