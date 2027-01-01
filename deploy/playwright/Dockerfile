FROM mcr.microsoft.com/playwright/mcp
ENTRYPOINT ["node"]
CMD ["/app/cli.js", "--headless", "--browser", "chromium", "--no-sandbox", "--port", "8931", "--host", "0.0.0.0", "--user-data-dir", "/data/telegram-web-profile", "--allowed-hosts", "telegram-web-browser.railway.internal"]
