"""Legal NHL goal-count decisions for different explicitly named loss objectives."""
import numpy as np

from nhl_distribution import probability_grid


def goal_decisions(rates):
    home,away,mass,_ = probability_grid(rates)
    marginals = (mass.sum(axis=1),mass.sum(axis=0)); axes = (home,away)
    result = {'exact_mode':[int(home[mass.argmax()//len(away)]),int(away[mass.argmax()%len(away)])]}
    for name,power in (('minimum_absolute_error',1),('minimum_squared_error',2)):
        losses = [(abs(axis[:,None]-axis[None,:])**power*probability[None,:]).sum(axis=1)
                  for axis,probability in zip(axes,marginals)]
        risk = losses[0][:,None]+losses[1][None,:]
        risk[home[:,None]==away[None,:]] = np.inf
        row,column = np.unravel_index(risk.argmin(),risk.shape)
        result[name] = [int(home[row]),int(away[column])]
    return result
