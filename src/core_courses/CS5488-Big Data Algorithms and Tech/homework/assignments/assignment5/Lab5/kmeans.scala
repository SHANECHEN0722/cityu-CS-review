import org.apache.spark.{SparkConf, SparkContext}

object KMeansApp {

  // Euclidean distance between two points.
  def distance(p: Vector[Double], q: Vector[Double]): Double = {
    require(p.length == q.length, "Points must have the same dimension")
    math.sqrt(p.zip(q).map { case (a, b) => math.pow(a - b, 2) }.sum)
  }

  // Return the candidate point nearest to q.
  def clostestpoint(
      q: Vector[Double],
      candidates: Array[Vector[Double]]
  ): Vector[Double] = {
    require(candidates.nonEmpty, "Candidate array must not be empty")
    candidates.minBy(candidate => distance(q, candidate))
  }

  // Add two vectors element by element.
  def add_vec(v1: Vector[Double], v2: Vector[Double]): Vector[Double] = {
    require(v1.length == v2.length, "Vectors must have the same dimension")
    v1.zip(v2).map { case (a, b) => a + b }
  }

  // Calculate the arithmetic mean of all points in a cluster.
  def average(cluster: Iterable[Vector[Double]]): Vector[Double] = {
    require(cluster.nonEmpty, "Cannot calculate the average of an empty cluster")
    val total = cluster.reduce(add_vec)
    total.map(_ / cluster.size.toDouble)
  }

  def main(args: Array[String]): Unit = {
    if (args.length < 1) {
      System.err.println("Usage: KMeansApp <input-file> [k] [max-iterations] [tolerance]")
      System.exit(1)
    }

    val inputPath = args(0)
    val k = if (args.length >= 2) args(1).toInt else 3
    val maxIterations = if (args.length >= 3) args(2).toInt else 100
    val tolerance = if (args.length >= 4) args(3).toDouble else 1e-6

    require(k > 0, "k must be positive")

    val conf = new SparkConf().setAppName("Lab5-KMeans")
    val sc = new SparkContext(conf)

    try {
      // Each line contains the coordinates of one point, separated by whitespace.
      val points = sc.textFile(inputPath)
        .filter(_.trim.nonEmpty)
        .map { line =>
          line.trim.split("\\s+").map(_.toDouble).toVector
        }
        .cache()

      val pointCount = points.count()
      require(pointCount >= k, s"Dataset must contain at least $k points")

      // Use the first k data points as deterministic initial centroids.
      var centroids = points.take(k).toArray
      var iteration = 0
      var converged = false

      while (iteration < maxIterations && !converged) {
        val oldCentroids = centroids

        // Assign every point to its nearest centroid.
        val clusteredPoints = points.map { point =>
          val nearest = clostestpoint(point, oldCentroids)
          (nearest, point)
        }

        // Recalculate each non-empty cluster's centroid.
        val updated = clusteredPoints
          .groupByKey()
          .map { case (oldCentroid, members) =>
            (oldCentroid, average(members))
          }
          .collect()
          .toMap

        // Retain the previous centroid if a cluster receives no points.
        centroids = oldCentroids.map(c => updated.getOrElse(c, c))

        // Stop when every centroid moves no more than the tolerance.
        val maxMovement = oldCentroids.zip(centroids)
          .map { case (before, after) => distance(before, after) }
          .max

        converged = maxMovement <= tolerance
        iteration += 1
      }

      println(s"Iterations: $iteration")
      println("Final cluster centroids:")
      centroids.zipWithIndex.foreach { case (center, index) =>
        println(s"Centroid ${index + 1}: ${center.mkString("[", ", ", "]")}")
      }
    } finally {
      sc.stop()
    }
  }
}
