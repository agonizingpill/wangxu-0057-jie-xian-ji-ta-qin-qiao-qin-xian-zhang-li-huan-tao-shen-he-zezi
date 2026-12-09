"""Learn correlated bench tension and bridge action in a joint latent space."""
from hashlib import sha256
import json

import numpy as np
from sklearn.cross_decomposition import PLSRegression

from core.errors import DomainError
from domain.history import INPUTS, OUTPUTS


def infer(record,references):
    if len(references)<20:
        raise DomainError(409,"Not enough same-bridge workbench measurements")
    features=np.array([[row[key] for key in INPUTS] for row in references],dtype=float)
    targets=np.array([[row[key] for key in OUTPUTS] for row in references],dtype=float)
    point=np.array([record[key] for key in INPUTS],dtype=float)
    if np.any(point < features.min(axis=0)) or np.any(point > features.max(axis=0)):
        raise DomainError(409,"Instrument or kit measurements outside observed scope")
    model=PLSRegression(n_components=3)
    if np.linalg.matrix_rank(features-features.mean(axis=0))<3:
        raise DomainError(409,"Workbench corpus is rank deficient")
    model.fit(features,targets)
    predicted=model.predict([point])[0]
    return {"tension":round(float(predicted[0]),4),"action":round(float(predicted[1]),4),
            "training_rows":len(references),"latent_components":3},sha256(json.dumps(references,sort_keys=True).encode()).hexdigest()
