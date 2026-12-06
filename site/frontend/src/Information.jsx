export function Information() {
  return (
    <div className="site-sections">
      <section className="about-section" id="about" aria-labelledby="about-title">
        <div>
          <h2 id="about-title">Как работает COMPASS</h2>
          <p>COMPASS — учебный проект чата поддержки. Здесь можно попробовать путь от первого сообщения до ответа волонтёра.</p>
        </div>
        <ol className="support-steps">
          <li><strong>Напишите в чат.</strong> Выберите быструю тему или расскажите своими словами.</li>
          <li><strong>Дождитесь ответа.</strong> Волонтёр увидит обращение в очереди и ответит в этом же чате.</li>
          <li><strong>Продолжите разговор.</strong> Можно уточнить детали или рассказать, какой поддержки вы ждёте.</li>
        </ol>
      </section>

      <section id="topics" aria-labelledby="topics-title">
        <h2 id="topics-title">О чём можно поговорить</h2>
        <div className="topic-grid">
          <article className="topic-card">
            <h3>Тяжёлый день</h3>
            <p>Если накопилась усталость или хочется с кем-то поделиться тем, что произошло.</p>
          </article>
          <article className="topic-card">
            <h3>Отношения и перемены</h3>
            <p>Если сложно разобраться в конфликте, привыкнуть к изменениям или справиться с нагрузкой.</p>
          </article>
          <article className="topic-card">
            <h3>Следующий шаг</h3>
            <p>Если хочется обсудить варианты и понять, где искать поддержку.</p>
          </article>
        </div>
      </section>

      <section className="team-section" id="team" aria-labelledby="team-title">
        <div>
          <h2 id="team-title">Кто отвечает в чате</h2>
          <p>Волонтёры отвечают на обращения. Координатор получает уведомления о срочных запросах и долгом ожидании.</p>
        </div>
        <a className="button subtle" href="/volunteer">Войти как сотрудник</a>
      </section>

      <section className="faq-section" id="faq" aria-labelledby="faq-title">
        <h2 id="faq-title">Частые вопросы</h2>
        <details><summary>Что такое психологическая поддержка?</summary>
          <p>Это разговор, в котором можно рассказать о переживаниях, быть услышанным и обсудить, что поможет справиться с трудным моментом.</p>
        </details>
        <details><summary>С какими ситуациями можно обратиться?</summary>
          <p>Поводом могут быть тревога, усталость, конфликт, сложные перемены или желание, чтобы кто-то выслушал. В учебном чате используйте вымышленные примеры.</p>
        </details>
        <details><summary>Кто отвечает в чате?</summary>
          <p>В COMPASS ответы отправляет волонтёр. Если обращение помечено как срочное или долго остаётся непрочитанным, координатор получает уведомление.</p>
        </details>
        <details><summary>Нужно ли указывать имя или регистрироваться?</summary>
          <p>Чат открывается без регистрации. Указывать имя и контактные данные не требуется. Чтобы после перезагрузки вернуться к разговору, откройте чат в том же браузере.</p>
        </details>
        <details><summary>Обязательно ли выбирать тему?</summary>
          <p>Выбор темы можно пропустить. Напишите своими словами и нажмите Enter или «Отправить». Ctrl+Enter добавляет новую строку.</p>
        </details>
        <details><summary>Что значит «Срочная поддержка»?</summary>
          <p>Эта кнопка повышает приоритет учебного обращения в очереди. При непосредственной опасности обращайтесь в местную экстренную службу.</p>
        </details>
        <p className="muted">По материалам <a href="https://psyhelp.redcross.ru/">Российского Красного Креста</a>.</p>
      </section>
    </div>
  );
}

export function Footer() {
  return (
  <footer className="site-footer">
    <div className="footer-inner">
      <a className="footer-brand" href="/">COMPASS</a>
      <nav aria-label="Быстрые ссылки">
        <a href="#chat">К чату</a>
        <a href="#faq">Частые вопросы</a>
        <a href="/qr">Поделиться ссылкой</a>
      </nav>
    </div>
  </footer>
  );
}
