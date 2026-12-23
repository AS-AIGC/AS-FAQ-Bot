// 語言切換平滑滾動
document.querySelectorAll('a.lang-badge').forEach(link => {
    link.addEventListener('click', function(e) {
        e.preventDefault();
        const targetId = this.getAttribute('href');
        const targetElement = document.querySelector(targetId);
        if (targetElement) {
            targetElement.scrollIntoView({
                behavior: 'smooth',
                block: 'start'
            });
        }
    });
});

// 回到頂部功能
const backToTopBtn = document.getElementById('backToTop');

window.addEventListener('scroll', function() {
    if (window.scrollY > 300) {
        backToTopBtn.classList.add('visible');
    } else {
        backToTopBtn.classList.remove('visible');
    }
});

backToTopBtn.addEventListener('click', function() {
    window.scrollTo({
        top: 0,
        behavior: 'smooth'
    });
});

// 主題切換功能
(function() {
    const themeToggle = document.getElementById('theme-toggle');
    const themeIcon = document.getElementById('theme-icon');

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
    themeToggle.addEventListener('click', function () {
        currentTheme = currentTheme === 'light' ? 'dark' : 'light';
        updateTheme(currentTheme);
        // 儲存用戶手動選擇的主題
        localStorage.setItem('preferred-theme', currentTheme);
    });

    function updateTheme(theme) {
        // 設定 HTML 的 data-theme 屬性
        document.documentElement.setAttribute('data-theme', theme);
        // 更新圖標：淺色顯示月亮（表示可以切換到深色），深色顯示太陽（表示可以切換到淺色）
        themeIcon.textContent = theme === 'light' ? '\u{1F319}' : '\u2600\uFE0F';
        // 更新按鈕的 title 屬性
        const savedTheme = localStorage.getItem('preferred-theme');
        if (savedTheme) {
            themeToggle.setAttribute('title', theme === 'light' ? '切換到深色模式' : '切換到淺色模式');
        } else {
            themeToggle.setAttribute('title', theme === 'light' ? '切換到深色模式（目前跟隨系統）' : '切換到淺色模式（目前跟隨系統）');
        }
    }
})();
