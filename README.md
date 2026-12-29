# 🍃 Labkence: EvapoTranspiration Analyzer

We present Labkence, a disruptive platform that utilizes NASA’s satellite data at the service of smallholder farmers, specially in Chile. This way, Labkence will empower them to take critical water-related decisions informed with real data. Our platform not only delivers key metrics to farmers but also translates this data into simple, manageable insights tailored to general information about the farmer's land and resources. 

$$ET = \frac{R_n - G - H}{\lambda}$$


|  |  |
| :---: | :---: |
| ![Example farmland.](img/example_1a.png) | ![Example farmland.](img/example_1b.png) |

![Example farmland.](img/example_1c.png)

![Example farmland.](img/example_1d.png)

## Table of Contents
- [Introduction](#introduction)
- [Installation](#installation)
- [Usage](#usage)
  - [Jupyter Notebook](#running-the-jupyter-notebook)
  - [FastAPI](#running-the-fastapi-app)
- [Requirements](#requirements)
- [Contributing](#contributing)
- [License](#license)


## Introduction


Evapotranspiration (ET) is calculated using following the energy balance equation:

$$ET = \frac{R_n - G - H}{\lambda}$$

Where:
- **$R_n$** = Net radiation
- **$G$** = Soil heat flux
- **$H$** = Sensible heat flux
- **$\lambda$** = Latent heat of vaporization = $2.45 × 10⁶ \frac{J}{kg}$

### Component Calculations

**Soil Heat Flux:**
$$G = R_n \left(0.05 + 0.18 \cdot e^{-0.521 \times NDVI}\right)$$

**Sensible Heat Flux:**
$$H = \frac{\rho C_p (T_s - T_a)}{r_a}$$

Where:
- **$\rho$** = Air density
- **$C_p$** = Specific heat of air
- **$T_s$** = Surface temperature
- **$T_a$** = Air temperature
- **$r_a$** = Aerodynamic resistance
- **$NDVI$** = Normalized Difference Vegetation Index, calculated from Landsat bands.

[img]

## Installation

1. Clone the repository:

    ```bash
    git clone https://github.com/your-username/your-repo-name.git
    cd your-repo-name
    ```

2. Set up a virtual environment (optional but recommended):

    ```bash
    python3 -m venv venv
    source venv/bin/activate  # On Windows: venv\Scripts\activate
    ```

3. Install the required dependencies:

    ```bash
    pip install -r requirements.txt
    ```

## Usage

### Running the FastAPI App

1. Copy the settings and edit them:

    ```bash
    cp .env.example .env
    ```

    | Variable | Meaning |
    | --- | --- |
    | `DEMO_MODE` | `true` serves synthetic data, without an Earth Engine account |
    | `EE_PROJECT` | Google Cloud project registered for Earth Engine |
    | `EE_SERVICE_ACCOUNT_KEY` | JSON key of a service account, only for servers |
    | `ET_MODEL` | `tseb` (default) or `energy_balance` |
    | `CORS_ORIGINS` | Frontend URLs allowed to call the API, separated by commas |

2. For real data, log in once with `earthengine authenticate` and set
   `DEMO_MODE=false` and `EE_PROJECT`.

3. Start the server:

    ```bash
    uvicorn main:app --reload --env-file .env
    ```

4. Interactive documentation: `http://127.0.0.1:8000/docs`. Endpoints:
    - `GET /crops` - Crops that can be analyzed
    - `POST /analysis` - Monthly water use, crop need and heatmap of a field
    - `GET /get-image/{lat}/{lon}` - Satellite picture around a point
    - `GET /get-polygon-image/{x1}/{y1}/.../{x4}/{y4}` - Satellite picture of a field

### Deploying to Render

`render.yaml` deploys this repository and the frontend, on Render's free tier.

1. In Google Cloud, in the project registered for Earth Engine, create a service
   account with the roles *Earth Engine Resource Viewer* and *Service Usage
   Consumer*, and download a JSON key. Never commit it.
2. Push both repositories and give Render access to them.
3. In Render, choose *New > Blueprint* and this repository. Paste the project ID
   in `EE_PROJECT` and the content of the JSON key in `EE_SERVICE_ACCOUNT_KEY`.
4. If the addresses are not `labkence.onrender.com` and
   `labkence-api.onrender.com`, correct them in `render.yaml`.

The free backend sleeps after 15 minutes without use and takes about a minute to
wake up. Each visitor can make 30 analyses per hour, and all of them together 500
per day. The limits are in `labkence/rate_limit.py`.

### Models

- `tseb`: two-source energy balance from [geeet](https://github.com/kaust-halo/geeet).
- `energy_balance`: the equation above, with surface temperature and NDVI from
  Landsat 8/9 and weather from ERA5-Land.

Earth Engine only prepares the inputs. The models run locally with numpy.

What a crop needs is its FAO-56 crop coefficient (Kc) times the reference
evapotranspiration. λ does not change between crops. Crop values and their
sources are in `labkence/crops.py`; default planting months are assumptions, and the
farmer can choose another one.

### Tests

```bash
python -m pytest
```

### Running the example Jupyter Notebook

1. Install the notebook tools and start the server:

    ```bash
    pip install notebook geemap folium matplotlib pillow ipywidgets
    jupyter notebook
    ```

2. Open the `ET_processing.ipynb` file from the Jupyter interface.

## Requirements

All dependencies are listed in the `requirements.txt` file. You can install them using the following command:

```bash
pip install -r requirements.txt
```
