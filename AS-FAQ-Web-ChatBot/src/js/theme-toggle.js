// 主題切換功能
(function() {
    const themeToggle = $('#theme-toggle');
    const themeIcon = $('#theme-icon');

    // 偵測系統主題偏好
    function getSystemTheme() {
        if (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) {
            return 'dark';
        }
        return 'light';
    }

    // 初始化主題：優先使用 localStorage，否則使用系統偏好
    let currentTheme = localStorage.getItem('preferred-theme') || getSystemTheme();
    updateTheme(currentTheme);

    // 監聽系統主題變化（只在沒有手動設定時生效）
    if (window.matchMedia) {
        window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', (e) => {
            // 只有在用戶沒有手動設定主題時，才跟隨系統主題
            if (!localStorage.getItem('preferred-theme')) {
                currentTheme = e.matches ? 'dark' : 'light';
                updateTheme(currentTheme);
            }
        });
    }

    // 手動切換主題
    themeToggle.on('click', function () {
        currentTheme = currentTheme === 'light' ? 'dark' : 'light';
        updateTheme(currentTheme);
        // 儲存用戶手動選擇的主題
        localStorage.setItem('preferred-theme', currentTheme);
    });

    function updateTheme(theme) {
        // 設定 HTML 的 data-theme 屬性（DaisyUI 會根據此屬性應用主題）
        $('html').attr('data-theme', theme);
        // 更新圖標：淺色顯示月亮（表示可以切換到深色），深色顯示太陽（表示可以切換到淺色）
        themeIcon.text(theme === 'light' ? '🌙' : '☀️');
        // 更新按鈕的 title 屬性
        const savedTheme = localStorage.getItem('preferred-theme');
        if (savedTheme) {
            themeToggle.attr('title', theme === 'light' ? '切換到深色模式' : '切換到淺色模式');
        } else {
            themeToggle.attr('title', theme === 'light' ? '切換到深色模式（目前跟隨系統）' : '切換到淺色模式（目前跟隨系統）');
        }
    }
})();
