# Como contribuir

Issues e pull requests são bem-vindos: bugs, montagens com outras placas, novos comandos de voz,
traduções e melhorias na documentação.

## Preparar o ambiente

**Servidor (Python 3.11+):**

```bash
cd server
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt -c versoes-testadas.txt
python -m playwright install chromium
python -m pytest
```

**Firmware:** VS Code + extensão PlatformIO, abrindo a pasta `firmware`. Os testes da lógica rodam no PC com
`pio test -e native` (precisa de um compilador C++; no Windows: `winget install -e --id BrechtSanders.WinLibs.POSIX.UCRT`).

Tudo tem que passar antes de mudar algo. Antes de cada Build/Upload, o PlatformIO roda os testes sozinho
e para se algum falhar.

## Antes de abrir o pull request

- Rode `python -m pytest` no `server` e `pio test -e native` no `firmware`.
- Mudou a lógica do firmware? Coloque-a em `firmware/include/logic.h` e teste em `firmware/test/`.
- Mudou uma rota ou algo de segurança? Acrescente o teste em `server/tests/test_security.py`.
- Mensagens de commit no padrão [Conventional Commits](https://www.conventionalcommits.org/pt-br/)
  (`feat:`, `fix:`, `docs:`, `test:`...).
- Nunca inclua chaves, tokens, `server/.env`, `server/data/` ou o `.json` da conta de serviço do Google.

## Vulnerabilidades

Achou uma falha de segurança? Não abra uma issue pública: use **Security → Report a vulnerability** no
GitHub do projeto.

## Atualizar dependências

- **Servidor:** `pip install -U -r requirements-dev.txt` (sem o `-c`), rode `python -m pytest` e, se passar,
  gere o `versoes-testadas.txt` de novo com `pip freeze`.
- **Firmware:** troque as versões no `platformio.ini`, compile e rode os testes antes de gravar. Não atualize
  o NimBLE para a 2.x sem adaptar o `provisioning.cpp`.
