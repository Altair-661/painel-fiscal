# Painel de Metas Fiscais (TV)

Painel para TV que mostra, por operador, as guias de imposto em aberto da **meta atual**, com dados do Sistema Acessórias.
Roda 100% no PC ligado à TV e **não consome tokens do Claude**: ele fala direto com a API do Acessórias.

## Como funciona

- **Mini metas por data.** As guias do mês são divididas por marcos de vencimento (padrão: dia 15, 20, 25 e fim do mês).
  A tela mostra só a meta atual (ex.: tudo que vence até 15/12, ou seja ICMS do dia 08 e ISSQN dos dias 08, 10, 12 e 15).
  As guias de vencimento posterior **só aparecem quando a equipe zera a meta atual**.
- **Por operador.** Cada card mostra foto, nome, total em aberto e as linhas “10 ISSQN · vence 10/12”.
  O operador é o **responsável pela entrega** cadastrado na obrigação do Acessórias.
- **Entregue ou dispensada** sai da conta automaticamente.
- **Atualização de hora em hora** (ajustável). A tela consulta o servidor local a cada 30 s, então a mudança aparece logo após cada leitura.
- **Alerta geral:** faixa vermelha piscando no topo e som quando há guia em aberto vencendo **amanhã**, **hoje** ou **atrasada**.
- **Meta batida:** tela de comemoração com confete e som. Quando um operador zera a parte dele, aparece um aviso com um som curto.
- Guias **atrasadas do mês anterior** que ainda estão abertas entram na meta atual (em vermelho).

## Instalação (uma vez, no PC da TV)

1. Instale o **Python 3** (https://www.python.org/downloads/) e marque **“Add Python to PATH”** durante a instalação.
2. Descompacte esta pasta, por exemplo em `C:\PainelFiscal`.
3. No Acessórias, clique na **engrenagem (canto superior direito) › API Token**, gere o token e cole em `config.json` no campo `"token_api"`.
4. Dê dois cliques em **`iniciar.bat`**. Ele liga o servidor e abre o Chrome em tela cheia na TV.
   - A 1ª leitura demora alguns minutos (a API aceita 100 consultas/min e o painel lê empresa por empresa). Depois disso o painel abre na hora com a última leitura salva.
   - Para sair da tela cheia: `Alt+F4`.
5. *(Opcional)* Para ver a tela antes de configurar o token: **`iniciar_demo.bat`** (dados fictícios).

**Ligar sozinho com o Windows:** pressione `Win+R`, digite `shell:startup` e coloque ali um atalho para o `iniciar.bat`.

**TV com navegador próprio / outro PC:** abra `http://IP-DO-PC:8080` (o IP aparece em `ipconfig`). Se o navegador da TV bloquear som, clique uma vez na tela.

## Ajustes (`config.json`)

| Campo | O que faz |
|---|---|
| `marcos_dia` | Dias que fecham cada mini meta. Ex.: `[10, 15, 20, 31]` |
| `marco_dia_util` | `true` (padrão) = se o marco cair em sábado, domingo ou feriado, o corte vai para o próximo dia útil, acompanhando a prorrogação das guias. Ex.: marco 20 num domingo vira segunda, dia 21. O último marco nunca passa do fim do mês |
| `feriados_extras` | Feriados estaduais/municipais que também adiam o corte. Ex.: `["2026-08-15"]`. Os nacionais (inclusive Carnaval, Sexta-feira Santa e Corpus Christi) já estão no código |
| `alerta_dias_antes` | `1` = alerta quando falta 1 dia (e também no dia e para as atrasadas) |
| `atualizar_a_cada_min` | Intervalo de leitura do Acessórias (padrão 60) |
| `departamentos` | IDs dos setores. Fiscal = `18`, MEI = `36`. Ex.: `[18, 36]` |
| `obrigacoes` | Quais obrigações viram guia no painel e com que rótulo (veja abaixo) |
| `cards_por_tela` / `segundos_por_tela` | Com muitos operadores, a tela troca de página sozinha |
| `ocultar_operadores` | Nomes que não devem aparecer |
| `mostrar_somente_operadores` | Se preenchida, só esses operadores aparecem na tela (nome igual ao do Acessórias ou ID). Útil para esconder usuários de automação. Deixe `[]` para mostrar todos |
| `repassar_entregas_de` | Usuários genéricos cujas entregas vão para o responsável original: o responsável pelo prazo da obrigação ou, se o prazo também estiver com o usuário genérico, o responsável do setor no cadastro da empresa. Aceita nome ou ID do usuário (o ID aparece em `python painel.py --testar`). Ex.: `["Time Fiscal", "142440"]` (142440 = Altair) |
| `apelidos` | Nome curto na TV. Ex.: `{"Juliana Oliveira": "Ju Oliveira"}` |
| `meses_atrasadas` | Quantos meses para trás buscar guias atrasadas em aberto |

### Conferir quais obrigações entram

Rode no Prompt de Comando, dentro da pasta:

```
python painel.py --listar-obrigacoes
```

O comando lista os nomes de obrigação do setor e mostra em qual categoria cada um caiu, ou `(fora do painel)`.
Ajuste `contem` e `nao_contem` no `config.json` até ficar certo. Exemplo: o `nao_contem` do ICMS tira SPED, GIA e DeSTDA, que são declarações, não guias.
Dica: `" ISS"` com espaço na frente casa “ISS Retido” mas não casa “Emissão”.

`python painel.py --testar` confere se o token funciona e lista os usuários ativos com o ID de cada um.

## Fotos

A API do Acessórias não fornece a foto de perfil. Por isso, coloque a foto de cada pessoa na pasta `fotos/`
com o primeiro nome, o nome completo, a parte do e-mail antes do `@` ou o ID do usuário. Exemplos: `djan.jpg`, `juliana-oliveira.png`.
Sem foto, aparecem as iniciais num círculo colorido.

## Sons

Coloque `meta.mp3`, `alerta.mp3` e/ou `operador.mp3` na pasta `sons/`. Sem arquivo, o painel usa sons sintetizados.
Para testar a comemoração, abra `http://localhost:8080/?festa=1`.

## Segurança

O token fica só no `config.json` deste PC e nunca vai para o navegador da TV. Também dá para usar a variável de ambiente `ACESSORIAS_TOKEN` em vez do arquivo.
