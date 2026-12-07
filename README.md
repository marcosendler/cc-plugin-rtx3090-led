# cc-plugin-rtx3090-led

Plugin de dispositivo para o [CoolerControl](https://gitlab.com/coolercontrol/coolercontrol) (5.x) que controla o **RGB da MSI GeForce RTX 3090 Suprim X** (PCI `10de:2204`, subsystem `1462:3882`).

## Recursos

- Novo dispositivo **RTX 3090 LED** no CoolerControl, com o canal "LEDs da placa".
- Modos: **Cor fixa**, **Respiração**, **Piscando** (todos com 1 cor), **Arco-íris** e **Desligado**.
- **Brilho** de 20% a 100%, em passos de 20 (o limite do hardware). Aparece no seletor de "velocidade" da interface.
- **Cor, efeito e brilho por Mode:** a configuração fica gravada nos Modes do CoolerControl e é aplicada quando o modo é ativado.
- Não grava nada na memória flash da placa. O plugin aplica a configuração quando inicia e, a cada 30 s, lê o estado da placa e reaplica se algo tiver mudado.

## Requisitos

- Linux com driver NVIDIA proprietário e o módulo `i2c-dev` carregado (`/dev/i2c-*`).
- `i2c-tools` (`i2cset` e `i2cget`).
- CoolerControl 5.x.
- Python 3.11 ou mais recente, com `python3-venv`.

Para carregar o `i2c-dev` em todo boot:

```sh
echo i2c-dev | sudo tee /etc/modules-load.d/i2c-dev.conf
```

## Instalação

```sh
git clone https://github.com/marcosendler/cc-plugin-rtx3090-led.git
cd cc-plugin-rtx3090-led
sudo sh install.sh
```

O `install.sh` copia o plugin para `/var/lib/coolercontrol/plugins/rtx3090_led/`, cria o `venv` com `grpcio` e `protobuf` e reinicia o `coolercontrold`. O plugin roda como serviço `cc-plugin-rtx3090_led`, como root, para ter acesso ao I²C.

## Uso

1. Em **Devices → RTX 3090 LED → LEDs da placa**, escolha o modo, a cor e o brilho.
2. Para gravar no modo: ative o modo, ajuste a placa e use **salvar configurações atuais no modo**.

A última configuração fica em `/var/lib/coolercontrol/plugins/rtx3090_led/config.json`.

Logs: `journalctl -u cc-plugin-rtx3090_led`.

## Detalhes técnicos

O controlador RGB "v1" da MSI fica no endereço I²C `0x68`, no barramento **"NVIDIA i2c adapter 1"** da GPU. O plugin encontra esse barramento pelo nome em `/sys/bus/i2c/devices`. As escritas são SMBus byte-data:

| Registrador | Função |
|---|---|
| `0x22` | Modo: `0x13` fixa, `0x04` respiração, `0x02` piscando, `0x08` arco-íris, `0x01` desligado |
| `0x30` / `0x31` / `0x32` | R / G / B |
| `0x36` | Brilho (0–100, em passos de 20) |
| `0x38` | Velocidade do efeito (`0x04` lenta, `0x02` média, `0x01` rápida) |
| `0x26` | Escrito como `0x00` antes das cores |
| `0x3F` | Gravar na flash (o plugin não usa) |

A interface com o CoolerControl usa gRPC sobre o socket Unix `/run/coolercontrol-plugin-rtx3090_led.sock`. O código em `gen/` é gerado a partir dos `.proto` oficiais em `proto/`.

**Outras placas MSI:** muitas placas MSI das séries RTX 20 e 30 usam o mesmo controlador no mesmo endereço. Para outro modelo, confirme no OpenRGB se ele usa o controlador v1 e ajuste os textos. Use por sua conta e risco: escrever em endereços I²C errados pode afetar outros componentes da placa.

## Licença

Copyright © 2026 Marcos Endler.

Este programa é software livre: você pode redistribuí-lo e/ou modificá-lo sob os termos da **GNU General Public License**, versão 3 ou (a seu critério) qualquer versão posterior, publicada pela Free Software Foundation. Veja o arquivo [LICENSE](LICENSE).

Os arquivos em `proto/` vêm do projeto [cc-plugins](https://gitlab.com/coolercontrol/cc-plugins) do CoolerControl, e o código em `gen/` é gerado a partir deles.

## Créditos

**Autor:** Marcos Endler. E-mail: marcos@endler.com.br. Site: [endler.com.br](https://endler.com.br).

Referências:

- [OpenRGB](https://gitlab.com/CalcProgrammer1/OpenRGB) (GPL-2.0-or-later): mapa de registradores do controlador RGB de GPUs MSI.
- [CoolerControl](https://gitlab.com/coolercontrol/coolercontrol) e [cc-plugins](https://gitlab.com/coolercontrol/cc-plugins): API de plugins e arquivos `.proto`.

Este projeto não tem relação com a MSI nem com a NVIDIA, nem é endossado por elas. Use por sua conta e risco.
