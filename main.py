import argparse
from pymongo import MongoClient
import ffmpeg
from fractions import Fraction
# step 1 - add option for the Baselight file, Xytech file,video to process, Excel file to output,
# uploading to Vimeo, and the Vimeo CSV to output.

parser = argparse.ArgumentParser(description='THE CRUCIBLE Proj4')

# input files
parser.add_argument('--baselight', required=True, help='Baselight file to read')
parser.add_argument('--xytech', required=True, help='Xytech file to read')
parser.add_argument('--process', required=True, help='Video file to process')

# output files
parser.add_argument('--excel', required=True, help='Excel file to output')
parser.add_argument('--vimeo', action='store_true', help='Upload rendered shot to Vimeo')
parser.add_argument('--csv', required=True, help='Vimeo status CSV to output')

args = parser.parse_args()
print(args) # TEMP

# step 2 - reuse Project 1
# read Xytech file,, get work order number, list of locations.
workOrder = None
xytechLocations = []

with open(args.xytech, 'r') as xytechFile:
    for line in xytechFile:
        line = line.strip()
        if not line:
            continue
        if line.startswith('Xytech Workorder'):
            workOrder = line.replace('Xytech Workorder', '').strip()
        elif line.startswith('/'):
            xytechLocations.append(line)

# read Baselight file: for each line, get the folder and its frame numbers.
with open(args.baselight, 'r') as f:
    file_1 = f.readlines()

baselightRecords = []

for lineSpace in file_1:
    res = lineSpace.split()
    if not res:
        continue
    baselightRecords.append(res)

# step 3 - fill  database (2 collections)
client = MongoClient('mongodb://localhost:27017/')
db = client['proj4']
#  collection 1: baselight - OG Baselight folder + frames (don't swap yet )
baselightDocs = []

for baselightRecord in baselightRecords:
    folder = baselightRecord[0]
    frames = [int(numStr) for numStr in baselightRecord[1:] if numStr.isdigit()]
    baselightDocs.append({'folder': folder, 'frames': frames})

db.baselight.insert_many(baselightDocs)

# collection 2: Xytech - work order + location
xytechDocs = []

for location in xytechLocations:
    xytechDocs.append({'workorder': workOrder, 'location': location})

db.xytech.insert_many(xytechDocs)

# read back out of the populated database, so the rest of the pipeline works
# off the DB instead of the originally-parsed, in-memory lists.
baselightRecords = [(doc['folder'], doc['frames']) for doc in db.baselight.find()]
xytechLocations = [doc['location'] for doc in db.xytech.find()]
workOrder = db.xytech.find_one()['workorder']


def swap_path(baselightFolder, xytechLocations):
    # drop the leading '/baselightfilesystemN' segment, then find the Xytech
    # location whose path contains the remainder (same approach as Project 1).
    parts = baselightFolder.lstrip('/').split('/')
    remainder = '/'.join(parts[1:])
    for location in xytechLocations:
        if remainder in location:
            return location
    return None


# group frames into ranges, using the swapped Xytech location as the output path
finalRecords = []

for folder, frameNumbers in baselightRecords:
    tempPath = swap_path(folder, xytechLocations)

    firstNumber = None
    previousNumber = None

    for tempNumber in frameNumbers:
        # assign firstNumber and previousNumber to temp, start range (25)
        if firstNumber is None:
            firstNumber = tempNumber
            previousNumber = tempNumber
        # continue sequence (26 = 25 + 1, cont)
        elif tempNumber == previousNumber + 1:
            previousNumber = tempNumber
        # sequence break (60 =/= 29 + 1, end)
        else:
            if firstNumber == previousNumber:
                frameRange = str(firstNumber)
            else:
                frameRange = str(firstNumber) + '-' + str(previousNumber)
            # save and append range
            finalRecords.append([tempPath, frameRange, firstNumber, previousNumber])
            # start new range at current number
            firstNumber = tempNumber
            previousNumber = tempNumber

    # flush last range after the loop ends
    if firstNumber is not None:
        if firstNumber == previousNumber:
            frameRange = str(firstNumber)
        else:
            frameRange = str(firstNumber) + '-' + str(previousNumber)
        finalRecords.append([tempPath, frameRange, firstNumber, previousNumber])

# step 4 - get video's length (DO THIS FIRST)
# -  ffprobe to get the video's frame rate and total number of frames.
videoInfo = ffmpeg.probe(args.process)
videoStream = next(s for s in videoInfo['streams'] if s['codec_type'] == 'video')
fps = float(Fraction(videoStream['r_frame_rate']))

if 'nb_frames' in videoStream:
    totalFrames = int(videoStream['nb_frames'])
else:
    totalFrames = round(float(videoInfo['format']['duration']) * fps)

print('fps:', fps, '| total frames:', totalFrames) # TEMP

# step 5 - timecode converter (weekly assignment 10)
# - do NOT add video's starting timecode.
# - ex: frame 77 should come out as 00:00:03:05 in timecode


# step 6 - find the marks inside the video

# step 7 - make thumbnails

# step 8 - make XML file

# step 9 - render each shot with watermarks (+EC)

# step 10 -upload to Vimeo (weekly assignment 11)

# step 11 - make the vimeo CSV
