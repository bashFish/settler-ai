import json
import random

import numpy as np

from building.actualbuildingfactory import ActualBuildingFactory
from misc import parse_buildings
from events import UiEvent, GameEvent

buildings, _, _ = parse_buildings()

rows = 50
cols = 50


from abc import ABC, abstractmethod
class Building(ABC):
    @abstractmethod
    def process_tick(self):
        pass


#TODO: evnt queue
#TODO: wie heisst da paradigma fuer buildingqueue/process tick?
class Environment(object):
    def __init__(self):
        #TODO: not best-practice to do io in constructor
        try:
            with open('../config/initial_state.json') as fp:
                self.state_dict = json.load(fp)
        except FileNotFoundError:
             # Fallback for when running from root or different structure
             import os
             path = os.path.join(os.environ.get('SETTLER_PATH', '.'), 'config/initial_state.json')
             with open(path) as fp:
                self.state_dict = json.load(fp)

        self.produced_dict = {'wood': 0, 'plank': 0}

        self._ui_events = []
        self._game_events = []

        self.tick = 0
        self.latest_state_tick = 0

        self.landscape_occupation = np.zeros((rows, cols), int)
        self.landscape_resource_amount = np.zeros((rows, cols), int)
        self.owned_terrain = np.zeros((rows, cols), int)

        #TODO: are these environment or to be moved to game?
        buildings_conf, _, _ = parse_buildings()
        self._building_factory = ActualBuildingFactory(buildings_conf)
        self.buildings = []
        self.availableCarrier = 0
        self.busy_carriers = []

        self.settler_score_penalty = 0

    def add_game_event(self, event, data=None):
        assert type(event) is GameEvent
        self._game_events.append((event, data))

    def add_ui_event(self, event, data=None):
        #print("before" + str(data))
        self._ui_events.append((event, data))
        #print("after")

    def fetch_reset_ui_events(self):
        if not self._ui_events:
            return []

        events = self._ui_events
        self._ui_events = []
        return events

    def fetch_reset_game_events(self):
        if not self._game_events:
            return []

        events = self._game_events
        self._game_events = []
        return events

    #TODO: should this be in game rather than environment?
    def increment_tick(self):
        # Handle busy carriers
        new_busy_carriers = []
        for ticks in self.busy_carriers:
            if ticks > 1:
                new_busy_carriers.append(ticks - 1)
        self.busy_carriers = new_busy_carriers

        self.availableCarrier = self.state_dict['carrier'] - len(self.busy_carriers)
        self.tick += 1
        self.settler_score_penalty += self.state_dict['settler']+self.get_num_constructions()*5 #10 was way too much, i guess
        #TODO: is order important?
        cur_buildings = self.buildings.copy()
        random.shuffle(cur_buildings)
        for b in cur_buildings:
            b.tick(self)
        self.state_dict['freeCarrier'] = self.availableCarrier

    def carrierAvailable(self):
        return self.availableCarrier > 0

    def materialAvailable(self, material):
        return self.state_dict[material] > 0

    def get_nearest_storage_distance(self, coordinate):
        min_dist = float('inf')
        found = False
        for b in self.buildings:
            # Assuming Base and Storehouse are storage buildings.
            # We can also check config but names are standard here.
            # "Base" objectid=1, "Storehouse" objectid=5
            b_name = b.__class__.__name__ # Actually the class name might be different from config key?
            # Building factory creates instances of classes defined in building.py or dynamic?
            # ActualBuildingFactory creates generic Building instances? No, it uses config.
            # But the `Building` class has `config`.
            # We can check b.config keys or name if available.
            # b has `coordinate`.
            # Let's check how we identify building type.
            # We can infer from objectid or look at config name?
            # The config passed to Building constructor is the specific building config.
            # Let's check keys in config.
            is_storage = False
            if 'carrier' in b.config and b.config['carrier'] > 0: # Base and Storehouse have carriers
                 is_storage = True

            if is_storage:
                dist = np.sqrt((b.coordinate[0] - coordinate[0])**2 + (b.coordinate[1] - coordinate[1])**2)
                if dist < min_dist:
                    min_dist = dist
                    found = True

        return min_dist if found else 0

    def acquireMaterial(self, material, coordinate=None):
        self.state_dict[material] -= 1
        #self.state_dict["consumed_%s"%(material)] += 1
        self.availableCarrier -= 1
        if coordinate:
            dist = self.get_nearest_storage_distance(coordinate)
            if dist > 0:
                self.busy_carriers.append(int(dist))
        return material

    def addMaterial(self, material, coordinate=None):
        self.state_dict[material] += 1
        self.produced_dict[material] += 1
        self.availableCarrier -= 1
        if coordinate:
            dist = self.get_nearest_storage_distance(coordinate)
            if dist > 0:
                self.busy_carriers.append(int(dist))

    def check_coordinates_buildable(self, coordinate):
        return self.landscape_occupation[coordinate] == 0 and self.owned_terrain[coordinate] # and coordinate not in [b.coordinate for b in self.buildings]

    def construct_building(self, coordinate, building):
        if self.check_coordinates_buildable(coordinate):
            self.buildings.append(self._building_factory.create_building(building, coordinate))
            self.landscape_occupation[coordinate] = -buildings[building]['objectid']
            return True
        return False

    def do_add_building(self, coordinate, building):
        self.landscape_occupation[coordinate] = buildings[building]['objectid']
        #TODO:
        #self.buildings.append(self._building_factory.create_building(building, coordinate))

        if 'settler' in buildings[building]:
            self.state_dict['settler'] += buildings[building]['settler']
        if 'carrier' in buildings[building]:
            self.state_dict['carrier'] += buildings[building]['carrier']

        if 'borderextend' in buildings[building]:
            extend = buildings[building]['borderextend']
            #TODO: check coordinates!
            arr = self.reduceArrayToRadius(self.owned_terrain, coordinate, extend)
            arr[:,:] = 1
            #[(coordinate[0] - extend):(coordinate[0] + extend + 1), (coordinate[1] - extend):(coordinate[1] + extend + 1)] = 1
            return 'extend'
        return True

    def delete_at(self, cell):
        self.landscape_occupation[cell] = 0
        self.landscape_resource_amount[cell] = 0
        for i, b in enumerate(self.buildings): #TODO: make this lookup faster?
            if b.coordinate == cell:
                if 'settler' in b.config:
                    self.state_dict['settler'] -= b.config['settler']
                if 'carrier' in b.config:
                    self.state_dict['carrier'] -= b.config['carrier']
                del self.buildings[i]
        #TODO: should this event be thrown here?
        self.add_ui_event(UiEvent.DELETE_CELL, cell)

    def reduceArrayToRadius(self, array, coordinate, radius):
        x_start = max((coordinate[0]-radius),0)
        y_start = max((coordinate[1]-radius),0)

        return array[x_start:(coordinate[0]+radius+1), y_start:(coordinate[1]+radius+1)]

    def findReduceRessource(self, ressource, coordinate, radius, reduce=True):
        try_radius = [radius]
        if coordinate[0]-radius < 0:
            try_radius.append(coordinate[0])
        if coordinate[1]-radius < 0:
            try_radius.append(coordinate[1])
        if coordinate[0]+radius >= rows:
            try_radius.append(rows-coordinate[1])
        if coordinate[1]+radius >= cols:
            try_radius.append(cols-coordinate[1])
        for rad in sorted(set(try_radius)):
            dist = self.doFindReduceRessource(ressource, coordinate, rad, reduce)
            if dist is not None:
                return dist
        return None

    def doFindReduceRessource(self, ressource, coordinate, radius, reduce=True):
        ressourceid = 8 # wood
        occupation = self.reduceArrayToRadius(self.landscape_occupation, coordinate, radius)
        amount = self.reduceArrayToRadius(self.landscape_resource_amount, coordinate, radius)
        result = np.where(occupation == 8)
        if not len(result[0]):
            return None

        # Calculate distance to the found resource
        # result gives indices in the reduced array
        # we need to map them back to global coordinates to calculate distance properly?
        # Or just calculate relative distance in the reduced array.
        # The center of the reduced array (where building is) depends on boundaries.

        # reduced array is array[x_start:x_end, y_start:y_end]
        # x_start = max(coordinate[0]-radius, 0)
        # y_start = max(coordinate[1]-radius, 0)

        x_start = max((coordinate[0]-radius),0)
        y_start = max((coordinate[1]-radius),0)

        # Found resource at reduced index:
        rel_x = result[0][0]
        rel_y = result[1][0]

        # Absolute coords of resource:
        abs_x = x_start + rel_x
        abs_y = y_start + rel_y

        distance = np.sqrt((abs_x - coordinate[0])**2 + (abs_y - coordinate[1])**2)

        if reduce:
            amount[result[0][0],result[1][0]] -= 1
            if amount[result[0][0],result[1][0]] == 0:
                occupation[result[0][0],result[1][0]] = 0
                #TODO: should this event be thrown here?
                self.add_ui_event(UiEvent.DELETE_CELL, (coordinate[0]+result[0][0]-(occupation.shape[0]-1)/2,coordinate[1]+result[1][0]-(occupation.shape[1]-1)/2))
        return distance

    def get_num_constructions(self):
        return len([b for b in self.buildings if b.finished == False])

    # cut wood + explore is the objective
    #TODO: later: drop buildings
    # +self.state_dict['plank']*10+self.state_dict['wood']*5 #-(self.settler_score_penalty>>1)
    # cut all wood
    def get_score(self):
        return -np.sum(self.landscape_resource_amount[np.where(self.landscape_occupation == 8)])

    # TODO: seems like only proper methods are shareable thru process/manager :/
    def get_ticks(self):
        return self.tick, self.latest_state_tick

    def get_state_dict(self):
        return self.state_dict

    # TODO: seems to copy everything -> can this be efficient ??
    def get_landscape_occupation(self):
        return self.landscape_occupation

    def get_landscape_resource_amount(self):
        return self.landscape_resource_amount

    def get_owned_terrain(self):
        return self.owned_terrain

    def set_landscape_occupation(self, coords, state):
        self.landscape_occupation[coords] = state

    def set_landscape_occupation_complete(self, ls_occ):
        self.landscape_occupation = ls_occ

    def set_landscape_resource_amount_complete(self, ls_ra):
        self.landscape_resource_amount = ls_ra

    def __repr__(self):
        return "settler: %i  wood: %i  plank: %i\nticks: %i" % (self.settler, self.wood, self.plank)