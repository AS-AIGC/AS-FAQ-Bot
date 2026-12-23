(function () {
    const toggle = $('#info-toggle');
    const content = $('#info-content');
    const icon = $('#info-toggle-icon');

    if (!toggle.length || !content.length) return;

    toggle.on('click', function () {
        const expanded = !content.hasClass('hidden');
        if (expanded) {
            content.addClass('hidden');
            icon.removeClass('rotate-90');
            toggle.attr('aria-expanded', 'false');
        } else {
            content.removeClass('hidden');
            icon.addClass('rotate-90');
            toggle.attr('aria-expanded', 'true');
        }
    });
})();
